# Can Claude trade MNQ?

[Project overview](../README.md) · [How to run it](AI_TRADER.md#compare-many-days-with-claude)

I found no reliable profit in any setup I tested. I had Claude trade past days of Micro
Nasdaq futures (MNQ) in simulation. The first two versions made money for 14 days, then
lost it over the next 30. The last version made $3,083.00, but Claude said it might know
some of the dates. I then ran a memory check on two other Claude models. With the date
removed but news times left in, Sonnet 5.6 named the exact date on 20 of 20 days and Opus
5.5 on 14 of 20. With the chart disguised, they named 1 and 0.

## The test

- Claude saw finished price bars, indicators, market structure and the times of scheduled
  news. I never gave it the date or later prices.
- Trades filled at the next minute's open and paid fees and spread. Every entry needed a
  stop. My code enforced the risk limits.
- I took days from June to December 2025 in a fixed random order, and balanced up and down
  days for the main comparison.
- I scored simple rules on the same days. For the last two tests I set the pass mark before
  I saw any result.

I asked about 3,300 questions across all 142 full sessions in that period. These runs read
prices straight from the archive, so the
[database timing problem](SESSION_STRATEGIES.md#checking-an-older-database) does not
affect them.

## First two versions

Claude Opus 5.6 made a decision every 15 minutes. Both versions were ahead after 14 days. I
then ran each on the same 30 new days.

| After fees, one contract | First 14 days | Next 30 days | All 44 days | Trades ahead after an hour, or at the close if sooner |
|---|---|---|---|---|
| Intraday charts | +$788.00 | -$1,129.50 | -$341.50 | 51% of 151 |
| Plus daily and overnight charts | +$822.50 | -$1,680.00 | -$857.50 | 52% of 135 |
| Simple trend rule | -$244.50 | +$32.50 | -$212.00 | |
| Buy and hold | +$350.50 | -$2,069.50 | -$1,719.00 | |
| Sell and hold | -$532.50 | +$1,829.00 | +$1,296.50 | |

Claude picked the right direction about half the time. In the two versions, 142 of 151 and
126 of 135 trades hit their stop. Claude Sonnet 5.6 came close to breaking even over the
first 14 days, so I stopped testing it there.

## Last version

The last version made one decision a day at 10:00 and held until the close. I asked Opus 5.6
three times and used the majority answer. Over the 98 days I had not yet used, it made
$3,083.00. Price closed in its favor on 57% of days, below the 60% I had set as the pass
mark.

I then read the reasons it gave. One said:

> I recognize this session as probably 12 Aug 2025 and recall it closing higher, so this
> call may be biased by hindsight and should not count as a clean out-of-sample test.

| | Days | Profit | Winning days |
|---|---|---|---|
| Claude said it might know the period | 15 | +$2,749.50 | 11 |
| All other days | 83 | +$333.50 | 42 |

Most of the profit came from those 15 days. I cannot tell whether memory caused it. Claude
said it recalled how some of these days closed, so the test was contaminated and I do not
count the profit as skill.

On 10 of these days Claude said which way it remembered the day going, and price went that
way from 10:00 to the close each time. The majority answer matched the memory on 8 days and
won 7. It went the other way on 2 and lost both. That fits memory driving the profit but
does not prove it, since Claude also gave chart reasons for every trade.

I first counted 16 days. When I reread the reasons I dropped July 11, because Claude
mentioned a "tariff-style selloff" but never named a date or said it remembered the day.

## Memory check

Claude may have recognized other days and not said so. The
[memory check](AI_TRADER.md#check-whether-the-model-remembers-the-day) shows a model the
10:00 view of a past day and asks for the date. I picked 20 days in a fixed random order
and asked about each one twice, in separate questions:

- **Original:** the view Claude traded from, cut to the last five trading days.
- **Disguised:** the same chart without the market name or news times. I multiplied the
  prices by one random number and the volume by another.

I set the scoring before I ran it. A guess is close if it falls within three days of the
real date. To estimate luck, I scored the same guesses against the other days in the
sample.

| Model | View | Exact | Within three days | Expected by luck | Average confidence |
|---|---|---|---|---|---|
| Sonnet 5.6 | Original | 20 of 20 | 20 of 20 | 0.3 | 91% |
| Sonnet 5.6 | Disguised | 1 of 20 | 1 of 20 | 0 | 10% |
| Opus 5.5 | Original | 14 of 20 | 14 of 20 | 0.3 | 47% |
| Opus 5.5 | Disguised | 0 of 20 | 0 of 20 | 0 | 11% |

Sonnet gave this reason for one original view:

> An 08:30 CPI release with MNQ near 23,900, after a previous day that spiked to about
> 24,041 and closed near 23,859, matches the September 11, 2025 CPI morning following the
> Oracle-driven rally of September 10.

Sonnet also named one disguised day, September 3. It noticed the low volume on Labor Day two
days before. The disguise keeps the shape of the chart, so a model can still spot a holiday.

## Limits

- I told the models to name the date. I do not know how often they recognize a day while
  they trade.
- I ran the memory check on Opus 5.5 and Sonnet 5.6. Opus 5.6 made the $3,083.00.
- On 6 of the 15 days, only one of Claude's three answers said it might know the period.
- I removed the news and changed the prices together, so I cannot say which mattered more.
- A model that cannot name a date may still remember something about it.
- I checked 20 days in one market and asked once per view.
- I tested a few trading setups on seven months of one market. Daily results varied too
  much to rule out a small profit.
- I did not look for misalignment and make no claim about it.

## Next time

I would check whether a model knows the days before I look at its profit. I would also
record its answers before each day happens, and ask Claude to suggest fixed rules that I can
test over many years.

I have not published the run logs. The repository has the
[memory check](../backend/agent_memory.py) and the [trading runner](../backend/agent_days.py).
To run them you need your own market data and Claude login.
