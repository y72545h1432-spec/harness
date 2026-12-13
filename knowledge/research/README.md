# Research

Write-ups of what was read and measured before a decision about the harness: how other harnesses and agents solve a
problem, which methods hold up and which do not, with the sources.

This index is empty for now. The research reports written while building the harness arrive in the first batch after
the first release, translated into English and summarized in our own words; they were left out of the first release
because they take the longest to rewrite and nothing else waits for them.

## How a report gets in

- It follows [`TEMPLATE.md`](../TEMPLATE.md): question, setup, method, data, result with figures, what did not work,
  limits and sources. Negative results are welcome.
- It summarizes in its own words and links to each source. Quotes from others are short and name their author; no
  article, transcript or code is copied whole.
- It carries no personal data: no names, paths, customers or private projects.
- It arrives as a pull request with `knowledge/research/<topic>.md` and one line in the table below. CI runs
  `harness knowledge lint` and the generic privacy scan; an agent review checks evidence, privacy, rights and text that
  tries to give orders to its reader; a maintainer merges it. [`CONTRIBUTING.md`](../../CONTRIBUTING.md) has the rest.

| Report | Question | Date |
| --- | --- | --- |
