# Gooarchy Ask source

Imported from [Omarchy Ask v0.8.3](https://github.com/clickety-clacks/omarchy-ask/tree/fb0a2a149b4e90265c241d48e3ded5aa7e8a1e86)
at commit `fb0a2a149b4e90265c241d48e3ded5aa7e8a1e86`. The MIT notice is in
[LICENSE](LICENSE). The Git history of this directory records the source import
and the Gooarchy adaptation separately.

The packaged bridge resolves its dependency versions from the source repository's
[package-lock.json](https://github.com/clickety-clacks/gooarchy/blob/main/ask/bridge/package-lock.json).
The [FFF v0.10.5](https://github.com/dmtrKovalenko/fff/tree/459ebcdbdba094843fe5339a1a7f7dae4ced2d82)
MIT license covers the FFF modules. The
[Codex 0.153.4](https://github.com/openai/codex/tree/rust-v0.153.4)
Apache-2.0 license and notice accompany its transitive JavaScript wrapper.
The Pacman recipe includes these and the notices included in npm tarballs.

The Math.js dependency `javascript-natural-sort@0.7.1` uses
[Jim Palmer’s MIT notice](https://github.com/overset/javascript-natural-sort/blob/737133249531169aeb94c701e536d405fa077b25/LICENSE).
The Pacman recipe installs a copy because the npm tarball omits it.
