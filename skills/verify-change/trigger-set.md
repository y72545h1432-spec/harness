# trigger-set of verify-change
# `+` triggers, `-` does not; `# requests` is something a user asks for, anything else says who handles it.
+ run the whole suite and tell me how many tests really pass and how many do not even run  # requests
+ before you tell me it is fine, break the code on purpose and see if any test goes red  # requests
+ check what the other team says by another path, do not just repeat their command  # requests
+ install the app in a clean folder and tell me if a dependency is missing  # requests
+ this version does not go out until someone who did not build it checks it  # requests
+ that green looks odd, tell me which test backs it and whether it was ever red  # requests
- check whether this skill triggers on the right requests and does what it says  # evaluation of a skill
- use the trigger log to measure if the accounting skill triggers when it should  # evaluation of a skill
- decide which batch goes first and when we accept this version  # product planning
- measure whether the grey text can be read on the dark background of the app  # interface review
- package and sign the installer of the new version  # release work
- a user writes that the app gives an error when it opens, answer them  # user support
