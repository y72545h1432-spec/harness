# Some failures look exactly like normal operation

A fallback that is safe by design can still be invisible in operation: if its failure mode has the same visible effect
as its normal mode, nobody can tell whether it is alive. The cases below failed for hours or days without a message.

## Method

Agent sessions on local tools, scripts run without a console, and HTTP clients, Windows 11, July to September 2026. Each
case was found by running the same input twice under different conditions, by reading a log that did not add up, or by
measuring memory on the real input.

## Result

- **A safe fallback that never ran (2026-07-21):** a local model judge could only overturn a "duplicate" verdict; on
  timeout it returned nothing and the old verdict stood. On the same 15 items it returned nothing 15 of 15 times with the
  model cold (the 45 s timeout expired) and overturned 15 of 15 twenty minutes later with the model warm. From outside,
  "judge down" and "judge agrees" looked the same.
- **A check that drops out when it matters most (2026-08-27):** a status check loaded a 9.6 MB state file whole, with a
  peak of 82.4 MB; a streaming read peaked at 1.5 MB (54 times less). It failed in 25 of 78 runs (32 %), always with
  `MemoryError`, which means only when the machine was at 89 to 98 % RAM: exactly when the status mattered.
- **The same failure four times in a row (2026-08-25):** a helper script sent four messages with the same summary line,
  copied from one fixed message in its code. The reader saw a summary that looked already handled and left the new
  content unread for two and a half hours. A careless slip varies; an identical repeat points to a constant in the tool.
- **A policy read as a glitch (noted 2026-08-31):** a client retried HTTP 429 like a dropped packet, for 4.5 s over three
  attempts. A 429 is the server stating a rate policy with its own window; two actions died in the first live run while
  the code believed it was being patient.
- **A prompt with no console (2026-09-29):** a build script launched without a console reached `getpass` to ask for a
  signing key password and waited 3.5 hours with no message. `getpass` reads the console, not standard input; without a
  console it does not fail, it waits.

## What helped

- Making the fallback visible: a counter or a log line for each time it was used, so "down" and "agreed" differ.
- Streaming large inputs in checks that must work under memory pressure.
- Treating a repeated identical failure as a property of the tool, not of attention.
- Separate handling for "transient" codes (408, 502, 503) and "policy" codes (429, honouring its retry window).
- Checking for an interactive console before asking for a secret, and failing at once with the flag to use instead.

## Limits

Each case was seen once or twice on one machine. The memory figures depend on the size of that state file.
