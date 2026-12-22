# Contributing to ctk-boost

Thank you for your interest in contributing to `ctk-boost`! Bug reports, documentation improvements, performance work, and pull requests are all welcome.

## Reporting Issues

Before opening a new issue, please search the [existing issues](https://github.com/MateusGPe/ctk-boost/issues) to see if it has already been reported. When reporting a bug, please include:

- Your OS, Python version, and CustomTkinter version
- Whether `ctk-boost` was installed from a wheel or built from source
- A minimal reproducible example or steps to reproduce the issue
- Any relevant traceback, warning, or output from `ctk_boost.check_compatibility()`

## Development Setup

Building from source requires:

- A C++20 compiler
- CMake `>= 3.24` and Ninja (or Make)
- Python `>= 3.10`
- Tcl/Tk development headers and stub libraries (`tcl-dev` and `tk-dev` on Debian/Ubuntu, `tcl-tk` via Homebrew on macOS)

Clone the repository and install it in editable mode with dev dependencies:

```bash
git clone https://github.com/MateusGPe/ctk-boost.git
cd ctk-boost
pip install -e ".[dev]"
```

## Running Tests

### Full test suite

To build `ctk-boost` and run all C++ tests, Python tests, and fuzzers in one step:

```bash
xvfb-run uv run python scripts/run_all.py
```

### Python tests

```bash
pytest
```

On headless Linux environments, run tests under `xvfb`:

```bash
xvfb-run -a pytest
```

### C++ tests

Configure and build with C++ tests enabled:

```bash
cmake -B build -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCTK_BOOST_BUILD_PYTHON=ON -DCTK_BOOST_BUILD_TESTS=ON
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

### Sanitizers (ASan / UBSan)

For changes to C++ code, running the sanitizer build is recommended:

```bash
cmake -B build-san -DCMAKE_BUILD_TYPE=Debug -DCTK_BOOST_BUILD_PYTHON=OFF -DCTK_BOOST_BUILD_TESTS=ON -DCTK_BOOST_ENABLE_SANITIZERS=ON
cmake --build build-san --parallel
ctest --test-dir build-san --output-on-failure
```

## Pull Requests

1. Fork the repository and create a branch from `main`.
2. Keep changes focused and minimal—avoid unrelated refactors in the same PR.
3. Add or update tests for new behavior or bug fixes when appropriate.
4. Make sure the relevant Python and/or C++ tests pass locally.
5. Open a pull request describing what changed and why.

## AI-Assisted Contributions

Contributions created with the help of AI tools (such as copilots, coding agents, or LLMs) are welcome. We use a lenient, practical policy:

- **You own what you submit.** Please read, understand, and verify all code, tests, and descriptions before opening a PR—don't submit unreviewed generated output.
- **Test your changes.** Make sure the code builds and the relevant test suite passes in your environment.
- **Brief disclosure is appreciated.** For substantial AI-generated changes, please add a short note in the PR description mentioning it (and the tool used, if helpful) so reviewers know what to look closely at. Routine autocomplete or small edits do not need disclosure.
- **Licensing.** Ensure you have the right to contribute the submitted code under this project's MIT License.
- **Be ready to iterate.** Maintainers may ask questions or request changes during review; please be able to explain and adjust your submission.

## License

By contributing to `ctk-boost`, you agree that your contributions will be licensed under the [MIT License](LICENSE).
