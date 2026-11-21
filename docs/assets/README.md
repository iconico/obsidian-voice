# README assets

| File | Purpose |
|------|---------|
| [social-preview.svg](social-preview.svg) | Export to PNG (1280×640) for **GitHub → Settings → Social preview** |
| `demo.gif` | 30–60s screen recording: record on phone → note appears in Obsidian (add when ready) |

## Create demo.gif

1. Record screen (Windows: Win+G, or OBS) showing:
   - Voice memo finishing on phone (or desktop upload script)
   - Cloud Run / local processing (optional, can skip)
   - Obsidian: inbox note + entity note with new catch-up bullet
2. Trim to ~30s, export as GIF (ezgif.com or similar)
3. Save as `docs/assets/demo.gif` and uncomment the line in the root README

## Social preview PNG

```powershell
# If you have Inkscape or similar, export social-preview.svg → social-preview.png at 1280×640
```

Upload `social-preview.png` in the GitHub repo settings. SVG alone is not used automatically by GitHub OG tags.
