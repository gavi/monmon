# Homebrew formula

Homebrew installs monmon from [gavi/homebrew-monmon](https://github.com/gavi/homebrew-monmon).
The [formula in this directory](Formula/monmon.rb) mirrors the live tap for reference.
Editing this copy alone leaves the Homebrew version unchanged.

## Updating the tap after a manual release

1. Open the new [PyPI release](https://pypi.org/project/monmon/#files) and find
   the source distribution (`.tar.gz`). Verify its SHA-256 against the local
   archive you uploaded.
2. In the tap checkout, update the top-level `url` and `sha256` in
   `Formula/monmon.rb`. Review the Python resources if dependencies changed.
3. Build and test the formula on macOS. On a Mac with monmon already installed,
   use the following commands from the tap checkout.

   ```sh
   brew audit --strict --formula gavi/monmon/monmon
   HOMEBREW_NO_AUTO_UPDATE=1 brew upgrade --build-from-source gavi/monmon/monmon
   brew test gavi/monmon/monmon
   monmon --version
   monmon --no-sudo
   ```

4. Push the verified formula to the tap. Copy it back to this directory in
   the monmon source repository so the two copies stay in sync.
