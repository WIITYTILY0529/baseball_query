# User instructions

How to use **Baseball Data Query System** day to day. For setup, how answers are made, and test results, see the [README](../README.md).

## Start and close

- Double-click **Baseball Data Query** on the desktop. The window opens in English.
- The **Data** box on the left shows when the data is ready: the Statcast pitch count and dates, the Retrosheet play count and years, and the model name.
- The first question after opening takes 5 to 10 seconds longer while the model loads.
- Closing the window frees the graphics memory. The Ollama server keeps running in the tray; you can quit it from there.
- Everything runs on this PC. Questions and data are not sent to any online service.

## Ask a question

1. Type a question in the box and press **Enter**. **Shift+Enter** starts a new line.
2. While it works, the window shows the step and the seconds elapsed. Most answers take 15 to 60 seconds.
3. The answer appears at the top of **Results**, newest first. The **Questions** box on the left lists every question; click one to jump to it.

You can also click one of the **Example Questions** on the left.

![The app when it opens: question box, example questions and the Data box](images/app_start.png)

## Write questions the app reads correctly

| Say | Why | Example |
|---|---|---|
| The season | A question without a year covers every season | "...in the 2024 regular season" |
| The kind of game | The default is the regular season | "including postseason", "in the playoffs", "regular season + All-Star game" |
| A minimum | Rankings without one can be led by tiny samples | "Minimum 50 swings." |
| Games or days | They give different answers | "back-to-back **games**" (69 for Greenberg) vs "back-to-back **days**" (59) |
| The player's full name | Spelling helps the model find the player | "Aaron Judge", not "Judge" |
| "by season", "by month", "graph", "trend" | Returns one row per point, which makes a chart | "Graph of Aaron Judge's home runs by season" |

Comparisons work: "Aaron Judge vs Shohei Ohtani home runs by season since 2018".

## Read the answer

An answer has these parts, top to bottom:

- **The sentence**, written by the model from the result rows only. If it does not match the rows, it is replaced by the plain values.
- **Player:** shown when a name belongs to more than one player, such as `Pedro Martinez (1992-2009)`.
- **Caution** in red: part of the question was not found in the SQL. The values may be for different conditions. Check the SQL before using them.
- **A chart**, when the result has a number column and either several rows or one row with matching number columns (see below).
- **The table** of result rows, with **Download CSV**.
- **Show evidence and SQL**: how the model read the question, the SQL, the original files read, why the SQL was checked again, and **Run the SQL again**, which reruns it without the model and compares the result.

![An answer with its sentence, chart controls, chart and table](images/answer_with_chart.png)

![Show evidence and SQL, opened: how the question was read, the SQL, the files read and Run the SQL again](images/evidence_and_sql.png)

**For anything important, read "How the question was read" and the SQL.** The app checks that the answer matches the query, but it cannot fully check that the query matches what you meant.

### Players who share a name

If a name belongs to several players and the question does not settle which one, the app shows a button for each, with their years and role. Click one and the answer continues.

![Choice buttons for the two players named Pedro Martinez](images/choose_player.png)

## Charts and downloads

- **Chart:** Line, Bar, Scatter, or Table only.
- **X:** the column along the bottom. **Y:** tick one or more number columns.
- **Groups:** one line or bar per value of a column, such as each player or season.
- Hover over a point or bar to see its exact value.
- **Download PNG** saves the chart (1280 × 960). **Download CSV** saves the table rows, which Excel opens. Both ask where to save, starting in Downloads.

## What the data covers

| Data | Covers |
|---|---|
| Totals, averages, streaks, game logs | 1897–2026 |
| Single plays: opposing pitcher, inning, runners, stolen bases, All-Star games | 1897–2026 |
| Pitch details: pitch type, speed, spin, location, exit velocity, swings | 2008–2026 |
| Bat speed | July 2023 onward |

The app cannot answer:

- **Pitch details before 2008.**
- **Facts not in the data**, such as nationality, salary, awards, or injuries.

## When something goes wrong

| You see | Try |
|---|---|
| "No matching records were found" | Check the name's spelling and the season. The true answer may also be zero. |
| A red **Caution** | Read the SQL. Ask again with the missing condition stated plainly. |
| An answer takes several minutes | Wait; the model sometimes rechecks its SQL. After 10 minutes it stops with a message. |
| "No answer" with an error | Ask again, worded differently. If it repeats, close and reopen the window. |
| Everything is slow | Close games or video editing; the model uses the graphics card. |

## Data notice

The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at 20 Sunset Rd., Newark, DE 19711.
