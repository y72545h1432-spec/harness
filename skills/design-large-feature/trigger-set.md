# trigger-set of design-large-feature
# `+` triggers, `-` does not; `# requests` is something a user asks for, anything else says who handles it.
+ before coding the Word import, design it properly and have it reviewed  # requests
+ we are adding a free and a paid plan to the app, plan it in depth before touching anything  # requests
+ the new installer is big and I want no surprises, write the design and have it attacked  # requests
+ the template converter touches half the app, specify it and review the implementation plan  # requests (asks for the design: done even if it does not apply)
+ I am about to start part 2 of the feature, I want the design reviewed first  # requests
+ while building the what's new panel I saw it changes the format of the release notes, design it before going on  # requests
- turn off the internal screenshot backup, and if there is no screenshot just say so  # does not change a contract
- move the pause calculation to its own module, it touches six files but nothing that is saved changes  # does not change a contract, the page is enough
- fix the spelling mistake in the empty list warning, it is one line  # small fix, normal flow
- we already decided to store templates as JSON and not SQLite, attack that decision before we go on  # a single decision
- review the diff of the converter I just committed and look for bugs  # code review
- check that the updater fix works before it ships  # verification of a change
- check whether the welcome screen text is easy to understand  # interface review
- how loud should a podcast be and where does that figure come from  # a professional standard
- add a date filter to the project list, write the tasks and let's start  # medium feature, normal planning flow
- make the product plan for this month and tell me what goes in and what stays out  # product planning
- review this delivery and tell me whether you accept it or send it back  # product acceptance
