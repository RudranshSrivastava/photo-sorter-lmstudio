# Photo Sorter for LM Studio

Sort a folder of photos and videos on Windows using a vision model you have installed in [LM Studio](https://lmstudio.ai/). Browse results, review exact duplicates, and move sorted copies between categories. The originals stay in place.

## Setup

1. Install Python 3.10 or newer and LM Studio with its native v1 API. Download an image-capable model in LM Studio.
2. For offline use, **turn off LM Link** and keep **Serve on Local Network** off. Start the local server in LM Studio. The sorter connects only to 127.0.0.1, but [LM Link](https://lmstudio.ai/docs/developer/core/lm-link) can forward requests to other devices.
3. For video sorting, put FFmpeg and FFprobe on PATH. Otherwise videos go to Needs review.
4. Open PowerShell in this folder and run the following commands once.

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Sort a folder

Double-click **Open Photo Sorter.cmd**. Keep the console open while using the dashboard at the address printed in the console. The launcher uses http://127.0.0.1:8767/ by default and picks a free port if that address is unavailable. Press Ctrl+C in the console to stop it after the job finishes.

The dashboard checks LM Studio for vision models. If none appear, check the server and select **Refresh models**. Choose your source and a separate, dedicated output folder with enough space for copies. Pick a model, optionally edit the categories or try a sample under Advanced, then select **Start sorting**.

The app rechecks availability, loads the model if needed, and tests it with a generated green image before scanning. It sends resized photos or sampled video frames and your category descriptions to the selected model. Invalid answers and unreadable media go to Needs review. Check the results before relying on them.

- The app groups byte-identical files under _Review/duplicates. Manual category changes apply to sorted copies.
- Rerunning in the same destination can replace or remove previously managed copies. Use a new output folder to keep a previous run.
- Treat the output reports, work folder and dashboard/data as private. They can contain file paths and model decisions. To clear cached classifications, stop the dashboard and remove work/classification.sqlite3.
- The app checks ports 1234 and 12341 in order. Set PHOTO_SORTER_LM_PORT for a different port, PHOTO_SORTER_LM_TOKEN for local API authentication, or PORT for a different dashboard port. Set variables in the environment that launches the app.

## Tests

Run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` from PowerShell. Tests use a local stub and generated images.

## Credits

Adapted from [Claude Photo Sorter](https://github.com/kairothq/claude-photo-sorter) by Divy Kairoth. See [LICENSE](LICENSE) for the MIT license.
