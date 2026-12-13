# Security policy

## Report a vulnerability

Please do not open a public issue or pull request. Use
[**Report a vulnerability**](../../security/advisories/new) in the Security tab of this repository: only the maintainer
sees it.

Include the version or commit, the steps to reproduce it and what an attacker gains. Replace any real key, token or
personal data with a made-up one.

This is a one-person project, so there is no guaranteed response time. You will get credit in the advisory unless you
prefer not to.

## Supported versions

Only the latest commit of `main` gets fixes.

## What counts

- A command or edit that a guard should stop and does not, or a way to disable the hooks or the configuration from inside
  an agent session.
- Text in a skill, a rule or a knowledge file that makes an agent act against its user.
- A secret or personal data in this repository or in its history.
- A way for a pull request to run code with more permissions than a fork should have.

## What a green check proves

A pull request runs its own copy of CI. The `windows` check proves nothing if the pull request touches what the check runs or
obeys, or who has to approve: `.github/`, `CODEOWNERS`, `docs/review/`, a `conftest.py`, any pytest or packaging configuration,
`harness/__main__.py`, `harness/governance/`, `harness/verification/`, `policy/`, `.privacy-allow`, `.gitleaks*`, or a new file or
package in the root folder, which can replace a tool that CI calls. `harness review-pr` writes a warning above its report when the
diff touches any of them, and a smaller one for `tests/` and the rest of the code; the maintainer reads those lines before merging.
Even without the first warning the check is weak evidence, because the tests import the code of the pull request.

## Limits of the guards

The guards reduce the damage an agent can do by mistake. They are not a sandbox: a program that the user already lets run
can do whatever the user can. They read the text of each command, so these are known limits and not vulnerabilities:

- reading a credential file or deleting a folder from a script on disk, from code fed through a heredoc, or through a path
  built at run time, and deleting from one-line code (`python -c`, `node -e`);
- what a request does with a token at the service the token belongs to;
- a token in a variable whose name the guard does not know, or that reaches the network client through a file, another program
  or a command that ran before;
- a package that is downloaded and run at once (`npx`, `uvx`, `pipx run`) or that a requirements file lists.

A command on one line that reads a listed credential file, dumps the environment or deletes a folder git could not give back,
and goes through, is a bug worth reporting.
