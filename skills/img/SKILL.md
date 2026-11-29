---
description: Generate or edit raster images (photos, illustrations, icons, mockups, textures, transparent cutouts) through Codex's built-in image generation on the user's ChatGPT subscription. Use when the user asks for an image or a task needs a bitmap asset; not for diagrams or icons better done in SVG/HTML.
argument-hint: "<what to draw> [where to save it]"
---

Make the image with the bundled script; pass only the prompt and the output path.

Request (may be empty): $ARGUMENTS

```bash
S="${CLAUDE_SKILL_DIR}/img.sh"
bash "$S" "<detailed prompt>" <out.png> [--aspect square|landscape|portrait] [--transparent]
bash "$S" "<what to change>" <out.png> --edit <existing.png>          # edit an image, keeps the rest
bash "$S" "<prompt>" <out.png> --ref <style.png> [--ref <other.png>]  # references for style/composition only
```

- It prints `<absolute path> (PNG image data, W x H)`. Never overwrites: an existing path becomes `-v2`, `-v3`...
- Takes ~35-45 s per image; for several images run the calls in parallel (`&` + `wait`).
- Write a specific prompt: subject, style (photo, flat icon, watercolor...), composition, lighting, colors, and any text that must appear verbatim.
- Default output: the project's asset folder if the image is for the project, else the scratchpad.
- After generating, Read the image to check it; fix problems with `--edit` on that file instead of starting over.
- If it fails with "codex CLI not found" or an auth error, tell the user to install Codex and run `codex login`.

## Output
Reply in the user's language with the path(s) and one line per image on what it shows; nothing else.
