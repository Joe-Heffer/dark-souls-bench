# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
* Strict mypy checking, coverage reporting, pre-commit hooks and a Makefile.
* CI on Python 3.11 to 3.13 (Linux) and 3.13 (Windows), CodeQL, Dependabot and a tag-driven release workflow.
* CLI tests.
* `py.typed` marker.
* Auto-merge of passing minor and patch Dependabot PRs, and a `pip-audit` CI job for known vulnerabilities.

### Changed
* Wider ruff rule set (`SIM`, `RUF`, `PT`, `C4`, `PTH`).

## [0.1.0]

### Added
* Boss-gauntlet harness, scoring, simulator backend, Windows backend, and Claude, scripted and random agents.
