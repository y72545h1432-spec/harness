# trigger-set of review-security
# `+` triggers, `-` does not; `# requests` is something a user asks for, anything else says who handles it.
+ check whether someone could slip a fake update into the app  # requests
+ see if there is any key or token inside the repositories  # requests
+ where do I keep the signing keys so they are not lost or stolen  # requests
+ write the plan for what to do if the site is hacked or a key leaks  # requests
+ review the security of the site before we open accounts  # requests
+ does any library we use have a known security problem  # requests
- sign the installer with the certificate and build the package  # release work
- set up the DNS of the new domain  # infrastructure
- write the privacy policy of the app  # legal work
- fix the updater bug that does not restart the app  # fixing code
- verify that this change works before publishing  # verification of a change
