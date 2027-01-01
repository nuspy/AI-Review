<p align="center"><img src="assets/header-light.webp" width="100%" alt="AI-Review"></p>

# AI-Review

<p align="center"><b>The review that happens before the push, not after the incident.</b></p>

Code is usually reviewed when it is already out: in a pull request nobody reads with care, or in production. AI-Review, `aigit` for short, reads it while it is still on your desk. It looks for what is wrong, what is missing, what has been written twice and what has been forgotten along the way. For each thing it finds it prepares a solution, tries it on a copy of your project, and then asks you.

It runs on your computer, with a model that runs on your computer too if you have one. No account, no service, no code sent away to be judged.

<p align="center"><img src="docs/screenshots/problems.webp" width="92%" alt="The list of problems found in a small shop project"></p>

<p align="center">part of the <a href="https://tadamoo.com">TaDaMoo</a> family<br><sub>⭐ Like it? A star helps other people find it.</sub></p>

## A review in three passes

<img align="right" width="180" src="assets/vignettes/how-it-works.webp" alt="">

You choose what to look at: the files you are about to commit, one commit, everything since last week, a couple of folders, or the whole project. Then `aigit` goes over it in three passes, each one cheaper than the next, and you can run just one of them.

The **first pass** is done by tools that never get tired and never guess. They know the rules of each language, the classic security mistakes, the passwords left in a file by accident. For Python, Go, Rust, C#, Java, JavaScript and TypeScript it uses the checkers that professionals already trust.

The **second pass** runs your own tests and notes which lines nobody ever tried.

In the **third pass** a model reads the code, one piece at a time, together with the code that calls it. It knows what the first two passes found and looks for what they cannot see: an error that is swallowed in silence, a check that is missing, a function that does three jobs. A second, sceptical reading then tries to prove the serious findings wrong before they reach you.

Results show up while the work goes on, so you can start fixing the first file while it is still reading the last. And if a tool could not run, it says so: an empty list never pretends to be good news.

<p align="center"><img src="docs/screenshots/live.webp" width="92%" alt="A review in progress, with the findings as they arrive"></p>

<br clear="right">

## A solution for every problem, and three answers for you

<img align="right" width="180" src="assets/vignettes/fixes.webp" alt="">

A list of a hundred problems is a burden. So for each one the model writes the change that solves it, across as many files as it takes, and tries it in a throw-away copy of your project: does it still run, is the problem gone, has a new one appeared, do the tests pass? You see the result next to the change, coloured line by line the way GitHub does.

Then you answer. **Accept**, and it is written to your files, as a small commit of its own on a separate branch. Your branch does not move until you merge, and any single correction can be undone later with one click. **Refuse**, and say why if you like. Or **ask for it differently**, in your own words, such as "keep the name of the function" or "put the shared part in its own file", and the model does it again. You can also just edit the text by hand.

Problems that sit in the same piece of code get one change that solves them together, so you never have to choose between two corrections of the same line. And since code keeps moving, every proposal remembers the code it was written for. When you accept one, the others notice: those that still fit stay, those that were overtaken are written again.

<p align="center"><img src="docs/screenshots/change.webp" width="92%" alt="A proposed change, with its checks and the box to ask for something different"></p>

<br clear="right">

## The functions nobody calls any more

<img align="right" width="180" src="assets/vignettes/state.webp" alt="">

When code is written quickly, with or without an AI, things come loose. A function that took days to get right loses its only caller in an unrelated change, nothing breaks, no test fails, and the feature is simply gone.

`aigit` finds the functions that nobody calls, and does not stop at the list. For each one it explains what it does, looks for another function that is connected and does the same job, tells you how the two differ, and goes back through the history to find the day and the commit in which it was cut off. Then it gives its opinion: this one was lost by mistake and should be connected again, that one was replaced by something better and can go.

<p align="center"><img src="docs/screenshots/orphans.webp" width="92%" alt="A function that lost its caller, with the commit that disconnected it"></p>

<br clear="right">

## The same thing written five times

<img align="right" width="180" src="assets/vignettes/generative.webp" alt="">

The same loader copied into three files. A chain of twenty `if` that grows at every new case. Four classes with the same methods and no common parent. Five values that always travel together from one function to the next. None of these is a bug, and each of them will become one the day you fix it in one place and forget the others.

`aigit` finds these repetitions all over the project and asks the model what they have in common. The answer is concrete: which design pattern joins them, what the shared part looks like, how many lines it saves. Sometimes the answer is that they only look alike and are better left as they are, and it tells you that too. If you like the plan, one click prepares the change, in all the places at once.

<p align="center"><img src="docs/screenshots/patterns.webp" width="92%" alt="Three near-identical functions and the way to join them"></p>

<br clear="right">

## The tests you never wrote

<img align="right" width="180" src="assets/vignettes/deterministic.webp" alt="">

`aigit` measures how much of your project your tests really run, folder by folder, and puts the most neglected functions at the top, including the files that no test has ever opened. From there it can write the missing tests for you, a few at a time.

Each test is tried before you see it, and it has to pass a little exam: it must **fail when the function is emptied**. A test that passes anyway proves nothing, and it is labelled that way. You read them and accept them one by one.

<p align="center"><img src="docs/screenshots/tests.webp" width="92%" alt="The coverage of the project and the tests waiting for a decision"></p>

<br clear="right">

## The libraries you depend on

Most of the code in a project was written by someone else. `aigit` lists every library and version you use and checks each one against the public archives of known vulnerabilities. It tells you which are dangerous, whether somebody is already exploiting the flaw, and which version fixes it. A library that was checked last week is not checked again today, unless you ask.

<p align="center"><img src="docs/screenshots/libraries.webp" width="92%" alt="The libraries of the project with their vulnerabilities"></p>

## Your own rules, in your own words

Every team has rules that no tool knows: "prices are never stored as decimals", "every message to the customer goes through the translation file". Write them in plain language in a file called `reviews.md`. The model divides them by theme and checks each theme on its own, so the tenth rule gets the same attention as the first. What a model looks for, such as security, simplicity, performance or the handling of errors, is described in text files that you can read, switch on and rewrite.

## A gate at the door

Once installed in a project, `aigit` also stands at the door. When you type `git push` it looks at what is leaving, and if something serious is in there the push stops and you are told why. You decide how serious is serious, tool by tool, and whether the opinion of the model may block at all: by default it only advises.

It has a good memory. If you say that a finding is a false alarm, or a risk you accept, it stays in the list in grey and never bothers you again. You can also take a picture of all the problems of an old project, so that only the new ones count. And if `aigit` itself breaks, your push goes through: a broken gate must not become a wall.

## From the ticket to the code

<img align="right" width="180" src="assets/vignettes/tickets.webp" alt="">

If your branch is named after a ticket, in Jira, GitHub, GitLab, Linear, Azure DevOps or YouTrack, `aigit` reads it, turns it into a list of things that must be true when the work is done, and checks your change against each of them. It can study a ticket before you start: what it really asks, which code is involved, a plan, the questions worth asking, and even a first draft of the implementation. Comments, replies and changes of state are prepared for you and leave only when you approve them, one at a time.

<br clear="right">

## Use it the way you like

**From the browser.** `aigit gui` opens a page that only your computer can see. It works on a phone screen as well as on a wide monitor, in light and dark.

**From an assistant.** `aigit` was built to be used by AI agents too. Claude Code, TaDaMoo and any other agent that speaks MCP can start a review, follow it while it runs, explain the findings to you in a conversation, and prepare the changes you ask for. The decisions stay yours: the instructions it comes with tell the agent to show and wait.

**From the command line.** Everything the page does is also a command, and every command can answer in JSON.

**In English or in Italian.** The page, the commands, the documents and what the model writes come in the language you choose, with a button at the top of the page or with `aigit lang en`.

**On paper.** A review can be saved as a document with diagrams, in HTML, PDF or Markdown, or in the format that other tools read.

<p align="center">
<img src="docs/screenshots/phone-orphans.webp" width="30%" alt="Functions nobody calls, on a phone"> 
<img src="docs/screenshots/phone-change.webp" width="30%" alt="A proposed change, on a phone"> 
<img src="docs/screenshots/phone-new.webp" width="30%" alt="A new review, on a phone">
</p>

## What leaves your computer

Nothing, unless you decide otherwise. With a local model the code never goes out. If you choose a model in the cloud, `aigit` asks for your consent first, removes passwords and keys from what it sends, and never sends the files that hold secrets. The check of the libraries sends only their names and versions.

## Install

<img align="right" width="180" src="assets/vignettes/install.webp" alt="">

You need Python 3.10 or newer.

```
git clone https://github.com/nuspy/AI-Review && cd AI-Review
pip install -e ".[analyzers,gui,mcp]"
```

Then, in the project you want to look after:

```
aigit install        # the gate on git push
aigit gui            # the page
```

To give it a model, open Settings in the page, or see [the reference](docs/reference.md). To give it to an assistant:

```
aigit skill install
claude mcp add -s user aigit -- aigit mcp
```

<br clear="right">

## Honest limits

<img align="right" width="180" src="assets/vignettes/honest-limits.webp" alt="">

An opinion of a model is an opinion. That is why it advises and does not block, why the serious ones are read twice, and why every change is tried before you see it. Coverage is measured through pytest: the Python it runs, and the JavaScript of the pages and scripts it opens. The connections to ticket systems were tested against simulated servers, not yet against the real ones. The model connects through [llmswitch](https://github.com/nuspy/llmswitch), which for now is installed next to `aigit`; everything that needs no model works without it. The page speaks Italian. It is a young tool by one author: expect some sharp edges.

Free for individuals and for organisations with revenue below 10 million dollars a year; the exact terms are in the [license](LICENSE).

All the details, the settings and the full list of commands are in the [reference](docs/reference.md).

<br clear="right">

---

*AI-Review is part of a small solar system of local-first AI products by Andrea Taini. The harness that runs the agents is [TaDaMoo](https://tadamoo.com); this is the gate that checks their code, and yours, before it ships.*

<p align="center"><sub>Part of the <a href="https://github.com/nuspy">nuspy</a> solar system · built by Andrea Taini, AI systems architect</sub></p>
