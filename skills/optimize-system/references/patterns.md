# Patterns that show up most

To recognize and test, not to walk through as a checklist. The numbers come from testing, not from here.

| Pattern | What it looks like | The simplest fix | How it is tested |
|---|---|---|---|
| **Redoing what was already done** | Opening, undoing or going back take as long as the first time | Store the result under a name derived from its content (inputs, settings and version); if it exists, use it. With a space cap | Do the same thing twice: the second time should be close to zero |
| **Redoing everything for one piece** | Time grows with the total size, not with what changed | Split into pieces with their own names and redo the ones that changed | The same change on a 10-page and a 400-page input: it should take about the same |
| **Building the result just to look at it** | Every change produces a full file only to view it | Show the original with the changes applied on the fly (a diff over the source, a preview drawn from the data) and build the file on delivery | Count how many full files are built before delivery: it should be zero |
| **Waiting until the end to show anything** | A progress bar and nothing to look at | Show the first useful thing: the part the person is looking at, in low quality, and improve it in the background | Measure time to the first useful thing, separately from time to the end |
| **Delivery quality for a quick look** | The quick preview uses the same settings as the final output | Two profiles | Before and after, and compare how it looks |
| **One after another without depending** | Steps in a row that do not use the previous result | In parallel, if memory allows; or prepare the next one while the person reads | Add up the steps and compare with the longest one |
| **The CPU doing the graphics card's job** | CPU at 100 % and the card idle | Use it when present and fall back to the CPU if it fails | The same job on both, on more than one machine if it is shipped |
| **A hundred short trips** | A process, a read or a query inside a loop | A single one with everything | Count the trips, not only the time |
| **Starting up every time** | The model, the browser or the connection are loaded per request | Keep it ready while in use and release it after a while | Separate startup from work |
| **Work nobody asked for** | Something is computed when opening a thing that is rarely used | Compute it on demand, or in the background with low priority | Remove it and see whether anyone notices |
| **Polling** | A timer that asks whether something changed | Get notified when it changes | Count calls with the app idle |
| **One lock for everything** | The window freezes while something that does not touch it works | Release the lock during the slow part | Press a button during the work and measure |
| **Repainting everything** | Every change redraws the whole screen | Change only what changed | The browser profiler, with a long list |
| **The person does the work** | Copy, paste, find a file, attach, repeat a piece of data | One tap and the program does the rest | Count taps and decisions |
| **Growth with use** | Temp files, logs or memory nobody cleans up | A cap and someone who cleans | Repeat 20 times and watch disk and memory |
| **A limit computed with the wrong measure** | A time or size cap derived from what is delivered rather than from the work to do | Compute it from the real work, or count from the last progress | Ask for a small piece at the end of something very long |
| **Slow or repeated guards** | The same check in three layers | One, in the layer that owns it | Count how many times it runs per request |

**Measuring traps:** the second run is fast because the OS already had the file cached; the machine was busy; the test
material was short; the function was measured and not the wait; saving on a step that weighs 3 % will not be felt.

**Storing traps:** the name must include everything that changes the result, also the program's version; a half-written file
must not look complete; and two copies of the truth contradict each other: what is stored can always be deleted and
rebuilt.
