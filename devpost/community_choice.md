# Community Choice — outreach plan (within the rules)

## Rules that bind us (verified 2026-12-01)
- Voting runs **Jan 15 2027 10:00 ET – Jan 29 2027 17:00 ET** on the Devpost gallery. Results are not shown publicly. The winner has the most **verified** votes (Devpost decides what is verified).
- Devpost Terms of Service (quoted in the rules): one vote per person per submission; no "manual or automated vote process or methods, or multiple e-mail addresses"; makers can be disqualified for "multiple or irregular votes from the same user or users", "vote manipulation", or attempts "to compensate voters".
- The prize is a QNX blog/social feature and swag, no cash. Its main value to us is visibility.

## What we will never do
- No incentives of any kind: no giveaways, raffles, discounts, swaps ("vote for mine, I'll vote for yours"), or paid promotion that asks for votes.
- No vote farms, Discord/Telegram "vote groups", bots, scripts, alt accounts, or asking one person to vote from several accounts.
- No asking people to vote without looking. Every message links the video first and asks people to vote **only if they think it deserves it**.
- No mass DMs to strangers, and no posting in channels whose rules forbid self-promotion. We are not posting in the QNX Discord's help channels at all; if it has a showcase channel, one post there, following its rules.
- We push **one** entry (Lockstep), not both, so our own supporters don't split their votes.

## Timeline
| When | What |
|---|---|
| Dec 14 (submission) | Devpost page complete; video public; README links the Devpost page. **No vote asks yet** (voting not open). |
| Dec 15 – Jan 14 | Share the *project* (not votes): technical write-up, demo clips, codelab. Build an audience that will want to vote. |
| Jan 15 (voting opens) | Post #1 on each channel: "voting is open, here is the 3-minute video, vote if you think it deserves it". |
| ~Jan 22 | One reminder per channel, with something new (e.g. a short clip of the ghost fork, or a write-up of a lesson learned). |
| Jan 28 | Last reminder in our personal networks only (close friends, classmates, colleagues), once. |
| After Jan 29 | Thank-you post with what we learned, whatever the result. |

## Channels
1. **Personal networks:** classmates, NUS clubs, friends and family who are interested. Direct messages are fine here because they know us; one message each, no pressure.
2. **LinkedIn** (both team members): technical post + video; reshare in January.
3. **X / Bluesky / Mastodon:** short thread with the ghost-fork GIF.
4. **Reddit:** only where self-promotion is allowed and on topic: r/robotics (showcase rules), r/QNX if active, r/MachineLearning only as a [P] project post on the *ideas* (help-request scoring), without asking for votes. Read each subreddit's rules on the day.
5. **Hacker News:** one "Show HN" in December about the open-source servo-bus driver or the help-request scoring idea, **without** any voting ask (HN dislikes vote solicitation).
6. **LeRobot / SO-101 community:** share the codelab and driver as a contribution (useful on its own), not as a vote ask.
7. **Devpost project page:** the "Updates" section keeps a changelog; the page itself is the conversion point.

## Post drafts

### LinkedIn — December (project, no vote ask)
> Robots that run learned models are taught to ask a human for help when they're unsure. But is anyone checking whether those asks were justified?
>
> For the QNX Global Hackathon we built **Lockstep**. When a simulated robot arm asks for help, a real-time core on QNX 8 holds the model (literally: it's blocked in the kernel until a human answers). Then we fork the moment in simulation, let the robot carry on alone, and see what would have happened. Each ask gets a verdict (justified, unnecessary, too late), and every justified ask becomes a regression test the next model has to pass.
>
> 3-minute demo: {{link.video}} · Code (Apache-2.0): {{link.repo}}
> Everything is simulated, and every number is labelled with where it was produced.

### LinkedIn / X — January 15 (voting open)
> Community voting for the QNX Global Hackathon is open until Jan 29. If you watch our 3-minute demo of Lockstep, robot help requests that get checked and turned into tests on QNX 8, and think it deserves it, you can vote here: {{link.devpost}}. One vote per person; thank you either way.

### X / Bluesky thread (3 posts)
> 1/ When a robot's AI asks for help, was it right to ask? We built a way to check, on QNX 8. [ghost-fork GIF]
> 2/ At the moment of the ask we fork the simulation: the ghost robot carries on alone. If it fails, the ask was JUSTIFIED. If it would have been fine, the ask was UNNECESSARY, and we say so.
> 3/ Justified asks become regression tests for the next model. Demo: {{link.video}} · code: {{link.repo}}. (Jan 15–29: community voting is open at {{link.devpost}} if you think it deserves a vote.)

### Personal message (people who know us)
> Hi! I spent the last few weeks on a QNX hackathon project about robots asking for help. There's a 3-minute video here: {{link.devpost}}. If you like it, public voting is open until Jan 29 (one vote per person, needs a Devpost login). No pressure at all, and thanks for looking.

### Reddit r/robotics (showcase rules permitting; December, no vote ask)
> **[Project] Scoring a robot policy's requests for help with a counterfactual "ghost" replay (QNX 8, simulated SO-101)**
> We hold the policy in an RTOS-side core when it asks for help, fork the sim at that tick and replay it without help K times. The ask is labelled justified / unnecessary / too late, and justified ones become held-out regression tests that gate the next release (a known-bad model must fail). Code and evidence: {{link.repo}}. Interested in critiques of the verdict design, especially the AMBIGUOUS case.

## Measuring (no vote data is public)
- Track only our own content: video views, repo stars, post engagement. Do not try to infer or scrape vote counts.
