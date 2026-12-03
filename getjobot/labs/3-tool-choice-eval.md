# Lab 3: the tool-choice eval

Ask the same questions of three models, twice each, on made-up data, and read the failures. No answers here:
write a prediction before each run.

Run everything from the repository root. How it works:
[getjobot.md](../../docs/reference/getjobot.md#the-tool-choice-eval).

## 0. Set up (free)

```bash
/opt/homebrew/bin/python3.14 -m venv getjobot/.venv
getjobot/.venv/bin/pip install -r getjobot/requirements.txt
getjobot/.venv/bin/python -m unittest tests.test_getjobot_evals_score tests.test_getjobot_evals_run
```

## 1. The questions (free)

Read `getjobot/evals/cases.toml` and add questions to it. Then:

```bash
getjobot/.venv/bin/python -m getjobot.evals.run check
```

Predict: which questions will Haiku fail? Which ones will differ between two runs of the same model?

## 2. One run (paid)

`--max-usd` is the limit for all runs together. It is checked before each call, so the last call can go a
little over it. Start with the cheapest model and look at the cost it prints.

```bash
set -a; . ~/.config/inter_prep/getjobot.env; set +a
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-haiku-5-5 --run 1 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run report
```

## 3. The other five (paid)

```bash
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-haiku-5-5 --run 2 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-sonnet-5-5 --run 1 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-sonnet-5-5 --run 2 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-opus-5-5 --run 1 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run run --model claude-opus-5-5 --run 2 --max-usd 3
getjobot/.venv/bin/python -m getjobot.evals.run report
```

## 4. Read the failures (free)

For each question that failed, or differs between columns:

```bash
getjobot/.venv/bin/python -m getjobot.evals.run report --case yesterday
```

- Is the model wrong, or is the expectation? An expectation corrected in `cases.toml` is applied by the next
  `report`, with no new run. What is the risk of correcting it after seeing the answers?
- Does a question that passed have a misleading answer? Use the `read` notes.
- Would a better tool description fix it? (That changes the set, so the runs must be paid for again.)
- With two runs each, which differences between models can be trusted?
- Which model is enough for the bot, and what is the reason?
