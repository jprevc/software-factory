# Retire the Security Sweep

The Owner chose to simplify the factory by ending scheduled and manual Security Sweeps. This supersedes the security rotation in ADR 0018 and its migration in ADR 0028. The factory no longer proactively looks for weaknesses in application repositories.

Remove the private Board caller first so it never references a missing reusable workflow. Remove the hosted job, skill, local worker and migration checks together. No replacement job runs locally.

Keep existing private findings, their labels and reporting history. Incident handling continues. The daily improvement Sweep still filters security findings out of public Pitches.
