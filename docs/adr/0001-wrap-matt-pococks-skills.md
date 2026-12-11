# Wrap Matt Pocock's skills, don't fork them

The factory's skills call mattpocock-skills (`triage`, `implement`, `tdd`, `pr`, `code-review`, `retro`, …) and add only what running headless needs: inputs as files, a `FACTORY_RESULT` line, no questions to a live person. A factory skill that behaves differently from the skill it wraps is a bug, unless a headless or security limit forces the difference, and then the skill says which limit. This keeps the factory's output what a live `/implement` session would produce and lets it pick up his skills' improvements without merging a fork.
