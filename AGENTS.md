# Agent notes

This repo follows `.cursor/rules/git-workflow.mdc`.

- Do all work on a branch. Open a pull request for Matt to review.
- Never commit or push to `main`. Never merge your own pull request. Never force-push.
- Matt squash-merges after review. Add new commits to update a branch. Do not rewrite history.
- Tests and lint must pass before a branch is ready: `ruff check .` and `pytest`.
- Keep commits focused. Say why in the message.
- The checker decides. Do not hide a scoring change inside wording.
- A storm wind hold uses the maximum gust in the scored storm window, overnight included, not only daytime gusts.
- Do not add secrets, OpenSnow credentials, or copied OpenSnow forecast text.
- Do not copy a rider's personal thresholds or home mountains in as product defaults.
- Every OpenSnow input path, including Daily Snow email, must ignore numbers older than 24 hours, and a test must cover each path.
- When an Open-Meteo file has both top and base series, score the top (skiing elevation) series and use the other only for spread.
- Daily Snow storm windows use the matched resort or region time zone, never a hard-coded America/Denver.
- Do not leave unused window helpers in the package. Delete them or call them.
