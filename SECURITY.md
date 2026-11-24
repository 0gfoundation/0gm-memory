# Security

## Reporting a vulnerability
Please do not open a public issue. Use GitHub's private vulnerability reporting on this repository (Security,
Report a vulnerability). We aim to reply within 3 working days and to fix confirmed issues in the next release. Tell us
the version, what you saw and how to reproduce it; never include a real key.

Supported versions: the latest release.

## Threat model
This package moves conversation text from your machine to 0G's router, so the main risks are:

1. **A secret in a transcript reaching the server.** Saved memory cannot be deleted selectively. Mitigations: tool
   output from sensitive files is dropped, the text is redacted before it is buffered, and redacted again on the exact
   request body before sending (`tests/test_memory.py::test_no_planted_secret_reaches_the_request_or_disk`).
2. **The API key leaking.** It is read from the environment (or the macOS keychain), sent only in the
   `Authorization` header over HTTPS, never logged, never written to disk, and hidden from `repr`. Local state is
   named by a one-way hash. Plain `http://` base URLs are refused unless `MSA_MEMORY_ALLOW_HTTP=1`.
3. **Mixing projects.** Everything in a wallet can appear in any answer. Use one key per project.
4. **Prompt injection through memory.** Quotes returned by `ask_memory` are past text, which may contain instructions
   someone once typed or a tool once printed. Agents should treat them as data.

## What redaction cannot catch
Redaction is pattern based. It will miss:
- secrets in a format it does not know, shorter than about 32 characters, and not assigned to a sensitive-looking name
  (for example a short password said in a sentence);
- personal data, customer names or confidential business information (add these to `.msamemoryignore`);
- secrets split across messages, encoded (base64 of a key file, for example), or inside images.

It may also remove harmless strings that look random, and `0x` + 64 hex values such as transaction hashes. Set
`MSA_MEMORY_NO_ENTROPY_REDACTION=1` to keep random-looking strings that match no known format.

If a project handles material that must never leave the machine, opt it out with a `.msamemoryignore` containing `*`.

## Hooks
The hooks run `uvx 0gm-msa-memory hook`, which reads the hook JSON from stdin and starts one detached
`0gm-msa-memory save` process. It never executes anything from the transcript.
