# DejaView

Find duplicate and near-duplicate images under one root folder (recursive). Review matches side by side and move unwanted copies to the **Trash** (macOS-safe by default).

## Requirements

- Python 3.11+
- macOS (Trash integration uses `send2trash`)

## Install

```bash
cd DejaView
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### HEIC / HEIF (optional)

```bash
pip install pillow-heif
```

The app registers `pillow-heif` automatically if installed.

## Run

```bash
python main.py
```

1. Choose a root folder.
2. Set **similarity threshold** (Hamming distance on perceptual hash; lower = stricter). Default `8`.
3. Click **Scan**.
4. Use **Previous** / **Next** to browse duplicate groups (exact byte, exact pixels, or similar).
5. Choose **Keep** for the file you want to retain; others in the group are marked to move to Trash, or use **Move others to Trash** to apply.

## How it works

- **Exact (bytes):** SHA-256 of the raw file.
- **Exact (pixels):** Same decoded width/height/mode and identical pixel data (e.g. same image, different container or metadata).
- **Similar:** Perceptual hash (`pHash` via [imagehash](https://github.com/JohannesBuchner/imagehash)); groups images whose hash Hamming distance is within your threshold.

Perceptual matching can produce false positives or miss heavy edits; tune the threshold for your library.

## License

Use at your own risk; always verify files before emptying Trash.
