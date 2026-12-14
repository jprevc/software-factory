# The dashboard writes variables with its own app

The Model setting lives in a `FACTORY_MODEL` repository variable on every repo where Runs start. The dashboard on bosgame writes it with the Dashboard app, a separate GitHub App with only Variables (write) and Metadata (read), whose private key stays on bosgame. The Factory app gets no new permission.

Why: the Factory app's key is a secret in every App repo, and workflows there mint tokens from it. With Variables (write) on the Factory app, any workflow holding that key could rewrite variables on every repo the app is installed on. A second app costs one more installation per repo, but keeps that power on the one host that needs it.

## Consequences

- The Dashboard app is installed on exactly the repos where Runs start: each App repo, the Board and this repo. The dashboard writes to every repo its installation can see, so installing it is a `setup-software-factory` step for each new App repo.
- The variables are the only copy of the Model setting. The Config tab reads them back from GitHub and shows any repo that differs.
- Without the Dashboard app's key on bosgame, the Config tab can't change the Model setting, and Runs use whatever the variables hold.
