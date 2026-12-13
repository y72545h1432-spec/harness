---
name: review-security
description: "Review the security of a product: threat model, where keys and secrets live and how they are rotated, review of the updater, the website and the accounts, secrets leaked in git, vulnerable dependencies and an incident plan. Does not sign, keep keys or fix the code."
---

# review-security

It finds and proves problems, and returns each one to whoever wrote the code or the configuration. It does not fix them, buy
certificates, sign an installer, set up hosting, DNS or CI, or decide whether a build is published. Signing keys stay with the
user. Reading privacy law, telling an authority and warning users about an incident belong to the user, with a lawyer where
needed.

## What it does

- writes the threat model of each component, with its assets, attackers and defenses
- defines where each key and secret lives, who uses it and how it is rotated if it leaks
- reviews the updater from the download until it applies the version
- reviews the website and the account service against the common failures listed by [OWASP](https://owasp.org/www-project-top-ten/)
- looks for leaked secrets in the history of the repositories and in the configuration files
- writes the incident response plan: who decides, what is turned off and what is announced
- checks the dependencies against published vulnerabilities and says which ones affect this product

Look for secrets with a tool that hides the value (for example `gitleaks --redact`), and never copy a secret into a report. Say
where it is and that it must be rotated: deleting the line does not remove it from the history. Test only systems that the user
owns or may test.

## Done when (in this order)

- each finding has its path, the concrete attack that uses it and the test that reproduces it; sign: one line per finding with
  path, attack and the command or case that reproduces it
- each key has written where it lives, who uses it and a rehearsed rotation; sign: the inventory of keys has a test rotation with
  its date
- the threat model covers every input that crosses a trust boundary; sign: each arrow of the diagram that crosses one has its
  threat and its answer
- the incident plan was rehearsed with a simulated case; sign: the rehearsal left a record with the time of each step
