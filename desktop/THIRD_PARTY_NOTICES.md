# Third-party notices

## cc-switch

<https://github.com/farion1231/cc-switch>, MIT License.

`src/csu_ai/claude_desktop.py` adapts from cc-switch's
`src-tauri/src/claude_desktop_config.rs` (read 2026-11-28):

- the Claude Desktop file layout it writes (`Claude/` and `Claude-3p/`
  `claude_desktop_config.json`, `Claude-3p/configLibrary/_meta.json` and
  `<id>.json`) and the per-OS base folders, including the Windows fallback to
  `Claude*` folder variants;
- the `deploymentMode` "3p" / "1p" switch in both config files;
- the `_meta.json` edit: register our entry in `entries` (renaming it in place
  if present), set `appliedId`, and on the way back remove only our entry;
- refusing files that are not JSON objects instead of overwriting them.

Test ideas in `tests/test_claude_desktop.py` (other entries kept in place,
unknown `_meta.json` shapes refused, user settings in our profile kept across
switches) follow cc-switch's tests in the same file. No code was copied
verbatim; the Python is a re-implementation.

```text
MIT License

Copyright (c) 2025 Jason Young

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
