"""Question -> SQL -> result rows -> checked answer, with the evidence kept at each step."""
import json
import re
import unicodedata
from pathlib import Path

from . import llm
from .data import QueryError

KNOWLEDGE = Path(__file__).resolve().parents[2] / 'knowledge'
MAX_CALLS = 6  # two SQL error fixes, plus one recheck each for a refusal, a blank result and a missing condition
ROWS_FOR_MODEL = 30
SUFFIX = r',? (?:Jr|Sr|II|III)\.?'  # the name columns leave these out
YEARS = r' \(\d{4}[^)]*\)'  # the years in the label of a player who shares a name
LONG_RESULT = 3  # with more rows than this, the table carries the answer and the sentence only introduces it
SQL_SCHEMA = {
    'type': 'object',
    'properties': {
        'interpretation': {'type': 'string'},
        'players': {'type': 'array', 'items': {'type': 'string'}},
        'answerable': {'type': 'boolean'},
        'sql': {'type': 'string'},
    },
    'required': ['interpretation', 'players', 'answerable', 'sql'],
}

SQL_PROMPT = """You turn baseball questions into one DuckDB SELECT statement.
You cannot see the data. Never answer from memory: the program runs your SQL and the rows are the answer.

Reply in JSON:
- interpretation: one or two English sentences stating how you read the question, including filters, definitions and minimums you used.
- players: full English names of the players the question names, as written in the SQL. Empty list if it names none.
- answerable: false only if these tables cannot answer the question.
- sql: one DuckDB SELECT. Return only the rows and columns that answer the question, with player names rather than only IDs, and clear column names. Empty string if not answerable.
  If the question asks for a chart, graph or trend, return one row per point, such as one row per season.

Tables and columns:
{schema}"""

ANSWER_PROMPT = """You report query results in English.
Use only the rows given. Never add facts, numbers or names from memory, and do not calculate new numbers.
Copy player names and numbers exactly as they appear in the rows.
Pitch, bat and exit speeds are in miles per hour (mph); spin rates are in revolutions per minute (rpm). Answer in one to three short sentences. {length}
Write plain sentences only: no table, list or Markdown. The window already shows the rows as a table."""
ANSWER_ALL = 'Mention every row.'
ANSWER_FIRST = 'State only the first row, then say that the full list is in the table below.'

# Text the program itself shows
TEXT = {
    'unanswerable': 'This data cannot answer the question.',
    'refused': 'The model said it could not answer, so it was asked to check once more.',
    'missing': 'Not found in the SQL: ',
    'was_blank': 'The result was empty or zero, so the conditions were checked again.',
    'sql_failed': 'No answer: the SQL error could not be fixed.',
    'not_found': 'No matching records were found. The true answer may be zero, or a name or condition may be wrong. '
                 'Please check the SQL in the evidence.',
    'one_row': 'Query result: ',
    'empty': 'not recorded',
    'table': 'The query result is in the table below.',
}
MONTHS = ['january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december']

ORDINALS = {'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5, 'sixth': 6, 'seventh': 7, 'eighth': 8, 'ninth': 9, 'tenth': 10}
ORDINAL_WORDS = '|'.join(ORDINALS)

# Words in the question -> a column (regular expression) that the SQL must then use, and the label shown when it does not
GAME_STREAK = r'(hitting|on.base|home.?run|homer|game) streak|(consecutive|straight|successive|back.to.back) games?\b|games in a row'
CONDITIONS = [
    (r'home game|away game|road game|at home|on the road', r'home_away|vis_home|top_?bot', 'home/away'),
    (r'left-handed pitch|right-handed pitch', r'p_throws|pithand', 'pitcher hand'),
    (r'left-handed (bat|hit)|right-handed (bat|hit)', r'\bstand\b|bathand', 'batter side'),
    (r'regular season', r'game_?type', 'regular season'),
    (r'\b(top|best|highest|lowest)\b.*against (left|right)-handed (bat|hit)', r'pitcher|player_name',
     'a ranking against left/right-handed batters lists pitchers (pitcher_name)'),
    # `pn` is text in the raw files, so without the cast '49' sorts before '8'.
    (r'\d(st|nd|rd|th)\b(?! (most|highest|lowest|best|inning))|\b(first|last|' + ORDINAL_WORDS + r') (career )?(home run|homer|hit|strikeout)|\b(' + ORDINAL_WORDS + r') (career )?pitch\b',
     r'\bpn\s*::\s*\w*int|cast\s*\(\s*(\w+\.)?pn\s+as\s+\w*int|at_bat_number',
     'order within the same day (retro_plays: ORDER BY date, right(gid, 1), pn::INT; statcast: ORDER BY game_date, game_pk, at_bat_number, pitch_number)'),
    (r'\d(st|nd|rd|th) (career )?pitch\b|\b(' + ORDINAL_WORDS + r') (career )?pitch\b',
     r'^(?=[\s\S]*at_bat_number)[\s\S]*pitch_number',
     'pitches are ordered by at_bat_number, then pitch_number (pitch_number restarts at 1 for every batter)'),
    (r'batting average|slugging', r'\b(at_bats|is_at_bat|ab)\b',
     'at-bats come from at_bats in batter_games (with pitch conditions, is_at_bat in statcast)'),
    (r'stolen base|\bst(eal|ole)', r'runner_on_',
     'a stolen base belongs to the runner, not the batter (runner_on_..._name)'),
    (r'\bst(eal|ole) second', r'^(?![\s\S]*runner_on_[23]b)[\s\S]*runner_on_1b_name',
     "a steal of second is by runner_on_1b_name only (sb2 = '1')"),
    (r'\bst(eal|ole) third', r'^(?![\s\S]*runner_on_[13]b)[\s\S]*runner_on_2b_name',
     "a steal of third is by runner_on_2b_name only (sb3 = '1')"),
    (r'(back.to.back|consecutive|straight|successive) (calendar )?days?\b|days in a row', r'play_date|game_date',
     'days are counted with a calendar date (game_date in batter_games, play_date in retro_plays, game_date::DATE in statcast)'),
    # Games in a row ignore days off, so every game must be numbered and dates must not be subtracted.
    (GAME_STREAK,
     r'\bgame_number\b|^(?![\s\S]*((play_date|game_date)(::\w+)?\s*[-+]|-\s*(\w+\.)?(play_date|game_date)|lag\s*\(\s*(\w+\.)?(play_date|game_date)|date_?diff))[\s\S]*\b(gid|game_pk)\b',
     'consecutive games are counted with game_number in batter_games, not by dates'),
    (r'changeup', r"'CH'|changeup", "changeup = 'CH'"),
    (r'curve', r"'(CU|KC)'|curve", "curveball = 'CU', 'KC'"),
    (r'slider', r"'SL'|slider", "slider = 'SL'"),
    (r'sweeper', r"'ST'|sweeper", "sweeper = 'ST'"),
    (r'sinker', r"'SI'|sinker", "sinker = 'SI'"),
    (r'cutter', r"'FC'|cutter", "cutter = 'FC'"),
    (r'splitter', r"'FS'|split", "splitter = 'FS'"),
    (r'four-?\s?seam', r"'FF'|4-seam", "four-seam = 'FF'"),
]


def schema_text(db):
    return '\n'.join(f'{view}(' + ', '.join(f'{name} {kind}' for name, kind in columns) + ')'
                     for view, columns in db.schema().items())


def knowledge_text():
    return '\n\n'.join(path.read_text(encoding='utf-8') for path in sorted(KNOWLEDGE.glob('*.md')))


def sql_system_prompt(db, use_knowledge=True):
    prompt = SQL_PROMPT.format(schema=schema_text(db))
    notes = knowledge_text() if use_knowledge else ''
    return f'{prompt}\n\nNotes about this data:\n{notes}' if notes else prompt


def plain(text):
    """Lowercase without accents, so 'Muñoz' and 'Munoz' match."""
    return ''.join(c for c in unicodedata.normalize('NFKD', str(text)) if not unicodedata.combining(c)).lower()


def _numbers(text):
    return re.findall(r'\d+(?:\.\d+)?', re.sub(r'(?<=\d),(?=\d{3})', '', text))


def without_table(answer):
    """Drop a Markdown table the model copied into its sentence; the window shows the rows as a table already."""
    lines = [line for line in answer.splitlines() if not line.strip().startswith('|')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def unsupported(answer, question, columns, rows, names=()):
    """Return what the rows do not support: invented numbers or names, a wrong speed unit, or a missing original name.

    names: players the SQL filtered on. They are backed by the data because the filter found rows.
    """
    source = plain(' '.join([question, *columns, *(str(value) for row in rows for value in row)]))
    source += ' ' + ' '.join(' '.join(date) for date in re.findall(r'\b(1[89]\d\d|20\d\d)(\d\d)(\d\d)\b', source))
    known = [float(n) for n in _numbers(source)]
    ranks = range(1, len(rows) + 1)

    def supported(text):
        value, digits = float(text), len(text.partition('.')[2])
        return value in ranks or any(abs(round(k, digits) - value) < 1e-9 for k in known)

    bad = [n for n in _numbers(answer) if not supported(n)]
    words = set(re.findall(r'[a-z]+', source + ' ' + plain(' '.join(names))))
    text = ''.join(c for c in unicodedata.normalize('NFKD', answer) if not unicodedata.combining(c))
    words |= {MONTHS[int(month) - 1] for month in re.findall(r'\b(?:1[89]|20)\d\d-?(0[1-9]|1[0-2])-?\d\d\b', source)}
    text = re.sub(r'(^|[.!?:]\s+|\n)[A-Z]', r'\1', text)  # the first word of a sentence is capitalized anyway
    bad += [w for w in re.findall(r'(?<![A-Za-z])[A-Z][A-Za-z]*[a-z]', text) if w.lower() not in words]
    if re.search('km', answer, re.I) and not re.search('km', question, re.I):
        bad.append('km/h')  # Statcast speeds are miles per hour
    spins = [i for i, column in enumerate(columns) if 'spin' in column.lower()]
    for row in rows:
        for value in (row[i] for i in spins if isinstance(row[i], (int, float))):
            shown = rf'{int(value)}(\.\d+)?' if value >= 100 else re.escape(str(value))
            if re.search(rf'(?<![\d.]){shown}\s*(mph|miles)', answer.replace(',', ''), re.I):
                bad.append(f'{value} rpm')  # spin is revolutions per minute
    asked = {plain(name) for name in names}  # the question names these, so the sentence may shorten them
    stated = rows[:1] if len(rows) > LONG_RESULT else rows
    bad += [value for row in stated for value in (re.sub(YEARS + '$', '', v) if isinstance(v, str) else v for v in row)
            if isinstance(value, str) and re.fullmatch(r"[a-z.'-]+( [a-z.'-]+)+", plain(value))
            and plain(value) not in asked and plain(value) not in plain(answer)]
    return bad


def is_blank(result):
    """True when the query found nothing: no rows, or only zeros and NULLs."""
    return all(value is None or value == 0 for row in result['rows'] for value in row)


def recheck_message(db, sql):
    """Ask the model to look again at a query that found nothing."""
    hints = [f"No player is named '{name}'. Closest names: {', '.join(close)}." for name, close in db.unknown_names(sql).items()]
    hints += [f"'{name}' has no rows in the table used, only in {table}: use {table}." for name, table in db.other_role(sql).items()]
    return '\n'.join(['The SQL ran but found nothing: no rows, or only 0 or NULL.', *hints,
                      'Check the spelling of names, that names are compared with name columns and not ID columns, the season, '
                      'the codes, and the choice of table. Reply in the same JSON format with corrected SQL, '
                      'or with the same SQL if the true answer really is zero.'])


REFUSAL_MESSAGE = ('Check once more. Totals, rankings and the Nth event can be computed from the tables. '
                   'Reply in the same JSON format with SQL, or with answerable false if the data really does not cover the question.')


def missing_conditions(question, players, sql):
    """Return what the question asks for but the SQL does not contain. Simple text checks; no model is involved."""
    found = [label for words, column, label in CONDITIONS
             if re.search(words, question, re.I) and not re.search(column, sql, re.I)]
    found += [year for year in dict.fromkeys(re.findall(r'(?<!\d)(?:1[89]|20)\d\d(?!\d)', question)) if year not in sql]
    found += [f'minimum {number}' for number in re.findall(r'(?:minimum(?: of)?|at least)\s*(\d+)', question, re.I)
              if not re.search(rf'(?<![\d.]){number}(?![\d.])', sql)]
    ordinal = re.search(rf'(\d+)(?:st|nd|rd|th)\b(?! inning)|\b({ORDINAL_WORDS}) (?:career )?(?:home run|homer|hit|strikeout|pitch\b)', question, re.I)
    if ordinal:
        n = int(ordinal[1] or ORDINALS[ordinal[2].lower()])
        if not re.search(rf'=\s*{n}\b|\bIN\s*\([^()]*\b{n}\b|OFFSET\s+{n - 1}\b', sql, re.I):
            found.append(f'select only event number {n} (LIMIT 1 OFFSET {n - 1})')
    found += [name for name in players if plain(name).split() and plain(name).split()[-1] not in plain(sql)]
    if re.search(r'\*\s*(365|366|372|30|31)\b', sql):
        found.append('months are not 30 days long; use a calendar date (game_date in batter_games, play_date in retro_plays, game_date::DATE in statcast)')
    if not players and not re.search(r"(batter|pitcher|name)\s*=\s*'", sql, re.I) and re.search(r'streak|consecutive|straight|in a row|back.to.back', question, re.I) \
            and any(re.search(r'date|gid|game_pk|game_number', window, re.I) and not re.search(r'batter|pitcher|name|team|player', window, re.I)
                    for window in re.findall(r'\bover\s*\(((?:[^()]|\([^()]*\))*)\)', sql, re.I)):
        found.append('count streaks for each player separately (PARTITION BY batter_name or pitcher_name in every window)')
    if re.search(r"'strikeout'", sql, re.I) and not re.search(r'strikeout_double_play', sql, re.I):
        found.append("a strikeout is events LIKE 'strikeout%', which includes strikeout_double_play")
    if re.search(r"\bplayer_name\s*(=|LIKE|IN)\s*\(?\s*'[^',]+'", sql, re.I):
        found.append("player_name is written 'Last, First', so use pitcher_name")
    rounded = re.findall(r'\bround\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)\s+AS\s+(\w+)', sql, re.I)
    if any(re.search(rf'ORDER\s+BY\s+(\w+\.)?{name}\b', sql, re.I) for name in rounded):
        found.append('order by the value before rounding')
    return found


def same_name_matches(players, question, text, sql=''):
    """Return the players of one shared name who fit the question. More than one means that the user must choose.

    text: the name as the question or the SQL writes it, where Jr. or Sr. may follow.
    """
    years = [int(year) for year in re.findall(r'(?<!\d)(?:1[89]|20)\d\d(?!\d)', question)]
    active = [p for p in players if any(p['first'] <= year <= p['last'] for year in years)] or players
    columns = {'batted': r'batter_name|runner_on_\db_name', 'pitched': 'pitcher_name'}
    used = [count for count, column in columns.items() if re.search(rf"\b({column})\s*(=|IN\b|LIKE)[^']*'{re.escape(text)}", sql, re.I)]
    found = [p for p in active if not used or any(p[count] for count in used)] or active
    if len(found) == 2:
        name = re.escape(re.sub(SUFFIX + '$', '', text))
        where = text if re.search(SUFFIX + '$', text) else question
        younger, older = (re.search(rf"{name},? ({word})\b", where, re.I) for word in ('jr|junior', 'sr|senior'))
        if bool(younger) != bool(older):
            found = [(max if younger else min)(found, key=lambda p: p['first'])]
    return found


def choose_players(db, question, sql, chosen):
    """Write the exact label of each shared name in the SQL. Return the SQL, the labels used, and a name the user must settle."""
    used = []
    for text in dict.fromkeys(re.findall(r"'%?([^'%]*)%?'", sql)):
        name = re.sub(f'{SUFFIX}$|{YEARS}$', '', text)  # the model may copy a label, but only the user or the question decides
        if name not in db.same_names:
            continue
        found = [p for p in db.same_names[name] if p['label'] == chosen.get(name)] \
            or same_name_matches(db.same_names[name], question, text, sql)
        if len(found) > 1:
            return sql, used, {'name': name, 'players': found}
        sql = re.sub(rf"'%?{re.escape(text)}%?'", f"'{found[0]['label']}'", sql)
        used.append(found[0]['label'])
    return sql, list(dict.fromkeys(used)), None


def unclear_name(db, question, chosen):
    """Find a shared name in the question itself, so that the user can be asked before the model starts.

    Only when all of its players had the same role; otherwise the SQL may show which one is meant.
    """
    words = plain(question)
    if re.search(r'\b(jr|junior)\b', question, re.I) and re.search(r'\b(sr|senior)\b', question, re.I):
        return None  # father and son are both meant; the SQL names each of them
    for name, players in db.same_names.items():
        if name not in chosen and plain(name) in words and re.search(rf'(?<![a-z]){re.escape(plain(name))}(?![a-z])', words):
            found = same_name_matches(players, question, name)
            if len(found) > 1 and len({p['role'] for p in players}) == 1:
                return {'name': name, 'players': found}
    return None


def career_before_statcast(db, question, players, sql):
    """A career question answered from statcast alone misses every season before 2008."""
    if not re.search(r'\bcar+e+r\b|debut', question, re.I) or db.used_views(sql) != ['statcast']:
        return []
    return [f'{name} debuted in {year}, but statcast starts in 2008'
            for name, year in db.debut_years(players).items() if year < 2008]


def streak_across_seasons(question, sql):
    """A streak ends with the season, so a question without one season needs a season in every window over the games."""
    if not re.search(GAME_STREAK, question, re.I) \
            or re.search(r'(across|over|span\w*) (the )?(seasons|years)|games played|played in', question, re.I) \
            or re.search(r"\bdate\s+LIKE\s+'\d{4}|(game_year|\bseason)\s*=\s*\d{4}", sql, re.I):
        return []
    windows = re.findall(r'\bover\s*\(((?:[^()]|\([^()]*\))*)\)', sql, re.I)
    by_number = re.search(r'\b(\w+)\.(\w+)\s*=\s*(?!\1\b)\w+\.\2\s*[-+]\s*1\b', sql, re.I)
    same_season = re.search(r'\.(\w*(?:season|year)\w*)\s*=\s*\w+\.\1\b|using\s*\([^)]*(season|year)|'
                            r'left\s*\(\s*\w+\.date\s*,\s*4\s*\)\s*=\s*left', sql, re.I)
    if (not by_number or same_season) and all(re.search(r'season|year|left\s*\(\s*(\w+\.)?date', part.split('ORDER BY')[0], re.I) for part in windows):
        return []
    return ['games in a row are counted within one season (use game_number in batter_games and '
            'add season to every PARTITION BY)']


def years_from_memory(question, sql):
    """The model sometimes limits a career to years it remembers wrongly, which drops seasons without any sign."""
    if re.search(r"(?<!\d)(1[89]|20)\d\d(?!\d)|\d0s\b|\b(this|last|past|recent\w*|current|rookie|debut|since|first|final) ", question, re.I):
        return []
    filters = re.findall(r"(?:\bdate\b|play_date|game_date|game_year|season|\bleft\s*\([^()]*\)(?:::\w+)?|year\w*\s*\([^()]*\))\s*"
                         r"(?:[<>=]+|LIKE|(?:NOT\s+)?BETWEEN|IN\s*\()\s*(?:DATE\s*)?([^A-Za-z]*(?:AND\s+(?:DATE\s*)?'?\d+)?)", sql, re.I)
    years = [year for part in filters for year in re.findall(r'(?<!\d)(?:1[89]|20)\d\d', part)]
    wrong = list(dict.fromkeys(year for year in years if year not in ('2007', '2008', '2026')))  # the limits of the two sources
    if not wrong:
        return []
    return [f'remove the years that the question does not mention: {", ".join(wrong)} (use every season, not career years from memory)']


def teammates_steals(sql):
    """On a double steal one row holds two stolen bases. Adding the flags then also counts the teammate's base."""
    inside = r'\(((?:[^()]|\((?:[^()]|\([^()]*\))*\))*)\)'
    added = [part for part in re.findall(r'\b(?:sum|filter)\s*' + inside, sql, re.I)
             if re.search(r'\bsb[23h]\b', part, re.I) and not re.search(r'runner_on_\db', part, re.I)]
    if not added or not re.search(r'runner_on_\db_name[^;]*\bOR\b[^;]*runner_on_\db_name', sql, re.I):
        return []
    return ["adding the stolen base flags also counts a teammate's steal on the same play: count the matching rows with count(*)"]


def counted_twice(sql):
    """Both sources hold the 2008-2026 games, so SQL that uses both must split the seasons between them."""
    both = re.search(r'\bretro_plays\b', sql, re.I) and re.search(r'\bstatcast\b', sql, re.I)
    retro_ends_2007 = r"<\s*(date\s*)?'?2008|<=\s*(date\s*)?'?2007|\band\s+(date\s*)?'?2007|date\s+like\s+'(1\d|200[0-7])"
    if not both or re.search(retro_ends_2007, sql, re.I):
        return []
    return ["both sources hold the 2008-2026 games, so they are counted twice: "
            "use batter_games or pitcher_games alone for totals and streaks, or retro_plays alone for play details; "
            "if both sources are really needed, give retro_plays the condition date < '2008'"]


GAME_KINDS = {'regular': 'regular', 'r': 'regular',
              'postseason': 'postseason', 'f': 'postseason', 'd': 'postseason', 'l': 'postseason', 'w': 'postseason',
              'worldseries': 'postseason', 'lcs': 'postseason', 'divisionseries': 'postseason', 'wildcard': 'postseason',
              'championship': 'postseason', 'allstar': 'allstar', 'a': 'allstar'}
POSTSEASON_WORDS = r'post-?season|playoffs?|world series|\b[an]?lcs\b|championship series|division series|wild[- ]?card'
ALLSTAR_WORDS = r'all[- ]?star'
WITH_WORDS = r'includ|\bplus\b|\+|\btoo\b|as well|combined|all games|every game'
KIND_SQL = {'regular': "game_type = 'regular' in batter_games and pitcher_games, game_type = 'R' in statcast, "
                       "gametype = 'regular' in retro_plays",
            'postseason': "game_type = 'postseason' in batter_games and pitcher_games, or the round in retro_plays or statcast",
            'allstar': "gametype = 'allstar' in retro_plays, since the per-game tables have no All-Star games"}
KIND_NAMES = {'regular': 'regular season', 'postseason': 'postseason', 'allstar': 'All-Star games'}


def game_kinds_asked(question):
    """The kinds of game the question means. The regular season is meant unless only other kinds are named
    without a word such as 'including' or '+'."""
    asked = {kind for kind, words in (('postseason', POSTSEASON_WORDS), ('allstar', ALLSTAR_WORDS))
             if re.search(words, question, re.I)}
    if not asked or re.search(r'regular season', question, re.I) or re.search(WITH_WORDS, question, re.I):
        asked.add('regular')
    return asked


def game_kinds_used(sql):
    """The kinds of game the SQL counts, or None when a NOT or <> makes it unclear.

    Each table use is read up to the next table use: a filter there sets its kinds; without one, the per-game
    tables count the regular season and postseason and the play tables every kind of game.
    """
    if re.search(r'game_?type\s*(<>|!=|not\b)', sql, re.I):
        return None
    uses = list(re.finditer(r'\b(statcast|retro_plays|batter_games|pitcher_games)\b', sql, re.I))
    used = set()
    for use, after in zip(uses, uses[1:] + [None]):
        part = sql[use.start():after.start() if after else len(sql)]
        found = set()
        for values in re.findall(r"game_?type\s*(?:=\s*('[^']*')|in\s*\(([^)]*)\))", part, re.I):
            found |= {GAME_KINDS.get(value.lower(), 'other') for value in re.findall(r"'([^']*)'", ''.join(values))}
        if not found:
            found = {'regular', 'postseason'} if use.group(1).lower().endswith('_games') else {'regular', 'postseason', 'allstar'}
        used |= found
    return used


def game_type_unset(question, sql):
    """The SQL must count the kinds of game the question means: regular season, postseason, All-Star, or a mix."""
    if not re.search(r'\b(statcast|retro_plays|batter_games|pitcher_games)\b', sql, re.I) \
            or re.search(r'spring training|exhibition', question, re.I):
        return []
    asked, used = game_kinds_asked(question), game_kinds_used(sql)
    if used is None or used - {'other'} == asked or (asked == {'postseason'} and used <= {'postseason', 'other'} and used):
        return []
    if asked == {'regular'} and re.search(r'regular season', question, re.I):
        return []  # that wording has its own check
    order = [kind for kind in KIND_NAMES if kind in asked]
    meant = ' + '.join(KIND_NAMES[kind] for kind in order)
    if asked == {'regular'}:
        meant += ' only, since the question names no other kind of game'
    elif asked == {'regular', 'postseason'}:
        return [f"kind of game ({meant}, and no All-Star games: game_type IN ('regular', 'postseason') "
                "in batter_games and pitcher_games)"]
    elif len(order) > 1:
        meant += ', each counted once and added together'
    else:
        meant += ' only'
    return [f"kind of game ({meant}: " + '; '.join(KIND_SQL[kind] for kind in order) + ')']


def ask(db, question, system_prompt, seed=0, temperature=0, on_step=lambda step: None, chosen=None):
    """Answer one question. The returned dict holds everything needed to check the answer.

    chosen: {shared name: label of the player the user picked}. When a shared name is still unclear, the returned
    dict has 'choose' with the name and its players, and no answer.
    """
    chosen = chosen or {}
    meant = ''.join(f'\n({label} is meant, not another player with the same name.)' for label in chosen.values())
    messages = [{'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': question + meant}]
    out = {'question': question, 'interpretation': '', 'sql': '', 'result': None, 'sources': [], 'attempts': [],
           'answer': '', 'missing': [], 'unsupported': [], 'answer_from_model': False, 'sql_messages': messages,
           'answer_messages': [], 'choose': unclear_name(db, question, chosen), 'same_name': []}
    if out['choose']:
        return out
    rechecked = set()  # each kind of recheck, and each list of missing conditions, happens once, so a correct answer cannot loop
    players = []

    def ask_again(kind, reply, sql, reason, message):
        rechecked.add(kind)
        out['attempts'].append({'sql': sql, 'error': reason})
        messages.extend([{'role': 'assistant', 'content': reply}, {'role': 'user', 'content': message}])
        on_step('recheck')

    on_step('sql')
    for _ in range(MAX_CALLS):
        reply = llm.chat(messages, SQL_SCHEMA, seed, temperature, think=True)
        plan = json.loads(reply)
        out['interpretation'], out['sql'], players = plan['interpretation'], plan['sql'].strip(), plan['players']
        players = [re.sub(SUFFIX + '$', '', name) for name in players]
        out['result'] = None
        if not plan['answerable']:
            if 'refusal' in rechecked:
                out['answer'] = TEXT['unanswerable']
                return out
            debuts = ' '.join(f'{name} debuted in {year}.' for name, year in db.debut_years(players).items()) if players else ''
            ask_again('refusal', reply, '', TEXT['refused'], f'{REFUSAL_MESSAGE} {debuts}'.strip())
            continue
        out['sql'], out['same_name'], out['choose'] = choose_players(db, question, out['sql'], chosen)
        if out['choose']:
            return out
        on_step('query')
        try:
            out['result'] = db.run(out['sql'])
        except QueryError as error:
            ask_again('error', reply, out['sql'], str(error),
                      f'The SQL failed:\n{error}\nFix it and reply in the same JSON format.')
            continue
        out['missing'] = (missing_conditions(question, players, out['sql'])
                          + career_before_statcast(db, question, players + out['same_name'], out['sql'])
                          + counted_twice(out['sql'])
                          + teammates_steals(out['sql'])
                          + streak_across_seasons(question, out['sql'])
                          + years_from_memory(question, out['sql'])
                          + game_type_unset(question, out['sql']))
        if out['missing'] and tuple(out['missing']) not in rechecked:
            ask_again(tuple(out['missing']), reply, out['sql'], TEXT['missing'] + ', '.join(out['missing']),
                      f'The SQL does not seem to apply this part of the question: {", ".join(out["missing"])}. '
                      'Add it and reply in the same JSON format, or send the same SQL if it is already applied.')
        elif is_blank(out['result']) and ('blank', recheck_message(db, out['sql'])) not in rechecked:
            # once per distinct message: a corrected spelling can still be in the wrong table
            ask_again(('blank', recheck_message(db, out['sql'])), reply, out['sql'], TEXT['was_blank'],
                      recheck_message(db, out['sql']))
        else:
            break
    if out['result'] is None:
        out['answer'] = TEXT['sql_failed']
        return out
    out['sources'] = db.sources(out['sql'])
    columns, rows = out['result']['columns'], out['result']['rows']
    if is_blank(out['result']):
        out['answer'] = TEXT['not_found']
        return out
    on_step('answer')

    def shown(value):
        return TEXT['empty'] if value is None else str(value).removesuffix(' 00:00:00')

    table = json.dumps([dict(zip(columns, map(shown, row))) for row in rows[:ROWS_FOR_MODEL]], ensure_ascii=False)
    length = ANSWER_FIRST if len(rows) > LONG_RESULT else ANSWER_ALL
    out['answer_messages'] = [{'role': 'system', 'content': ANSWER_PROMPT.format(length=length)},
                              {'role': 'user', 'content': f'Question: {question}\nHow it was read: {out["interpretation"]}\n'
                                                          f'SQL that produced the rows: {out["sql"]}\n'
                                                          'The SQL already did the filtering, ordering and counting, so the rows '
                                                          'are the answer. If the SQL picks the Nth event, the one row is that '
                                                          'event, even when a column such as pitch_number shows another number. '
                                                          'Say what a count really counts, as in the column name and in how the '
                                                          'question was read: a number of days, games or pairs of days is not a '
                                                          'number of home runs.\n'
                                                          f'Rows: {table}'}]
    names = [name for name in players if plain(name) in plain(out['sql'])]
    for attempt in range(2):  # a rejected sentence is rewritten once; the query result stays the same
        answer = without_table(llm.chat(out['answer_messages'], None, seed, temperature))
        out['unsupported'] = unsupported(answer, ' '.join([question, *out['same_name']]), columns, rows[:ROWS_FOR_MODEL], names)
        if not out['unsupported'] or attempt:
            break
        out['answer_messages'] += [{'role': 'assistant', 'content': answer}, {'role': 'user', 'content': (
            f'These parts do not match the rows: {", ".join(out["unsupported"])}. Write the answer again. Copy names from the rows '
            'and use only numbers from the rows.')}]
    # With a condition still missing, the sentence could state a wrong figure as fact, so only the values are shown.
    out['answer_from_model'] = not out['unsupported'] and not out['missing']
    if out['answer_from_model']:
        out['answer'] = answer
    elif len(rows) == 1:
        out['answer'] = TEXT['one_row'] + ', '.join(f'{column} {shown(value)}' for column, value in zip(columns, rows[0]))
    else:
        out['answer'] = TEXT['table']
    return out
