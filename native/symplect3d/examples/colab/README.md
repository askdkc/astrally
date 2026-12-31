# Run the GPU verification on Google Colab

**English** | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

This guide is for people who have never used Google Colab. It takes you from opening the notebook to saving the result and releasing the GPU.

**[▶ Open the notebook in Google Colab](https://colab.research.google.com/github/tuzuminami/symplect3d/blob/main/examples/colab/symplect3d_gpu_verify.ipynb)**

## What to expect

- Google Colab runs the notebook on a Google server, in your browser. You install nothing on your computer. You need a Google account.
- The notebook uses an NVIDIA GPU through headless Vulkan (Vulkan without a display). It does not use CUDA.
- Cell 3 runs `cargo test` with `--test-threads=1` because headless NVIDIA 580+ `libEGL_nvidia.so.0` can segfault (`SIGSEGV`) when multiple test threads create Vulkan instances/devices concurrently.
- Start with a T4 GPU. It is the usual choice on the free tier and uses fewer Compute Units (the credits of paid Colab plans) than the larger GPUs. Free GPUs are not always available.
- On a T4 runtime with 2 vCPUs, a full run (Rust installation, release build with `--features wgpu`, tests and `parity`) can take about 15–25 minutes. This is an estimate that has not been measured yet; the time depends on the runtime you get.

## How the page is laid out

The notebook is one long page that you read from top to bottom. It is divided into blocks called **cells**. Each step of this notebook has a heading, from **Cell 1** to **Cell 5**, followed by a box of code with a ▶ (run) button at its left. The text output of a cell appears under its box.

You do not need to read or edit the code. Some cells also have input fields and check boxes, shown beside or below the code.

Menu names below are given in English. If your Colab is in another language, the menus are in the same positions.

## Step 1: Check the GPU runtime

The notebook normally selects a T4 GPU by itself. To check, open the menu **Runtime → Change runtime type** and confirm:

| Setting | Value |
| --- | --- |
| Runtime type | `Python 3` |
| Hardware accelerator | `T4 GPU` |
| High-RAM (if shown) | Off |
| Runtime version (if shown) | Latest (recommended) |

Press **Save** if you changed anything.

## Step 2: Check the settings in Cell 3

Scroll down to the heading **Cell 3**. The box under it is titled **Build & Verification Parameters**.

`GIT_REF` selects the version of symplect3d to build:

- `main` (the default): the latest code.
- A release tag such as `v0.5.0`, once that tag has been published, or a commit SHA: use one of these to verify a fixed version.

Leave the other values at their defaults:

| Field | Default |
| --- | --- |
| `PARITY_WIDTH` | `1920` |
| `PARITY_HEIGHT` | `1080` |
| `PARITY_SAMPLES` | `4` |
| `PARITY_RUNS` | `3` |
| `RUN_GPU_RENDER_TESTS` | checked (`True`) |
| `RUN_FULL_TEST_SUITE` | unchecked (`False`) |

## Step 3: Turn on saving in Cell 4

Scroll down to the heading **Cell 4** (**Report Export Options**) and do this **before** you run the notebook:

- Check `DOWNLOAD_FILES` so your browser saves `symplect3d_gpu_report.json` and `symplect3d_gpu_report.md` when the run finishes.
- Check `SAVE_TO_DRIVE` if you also want a copy in your Google Drive (or instead of downloading). Colab asks for access to your Drive near the end, when Cell 4 runs, so watch for the prompt. The copies go to `MyDrive/symplect3d_gpu_reports/` and are named `symplect3d_<gpu>_<commit>_<time>.json` and `.md`.

The files of the runtime are deleted when you disconnect, so save the report first.

## Step 4: Run all cells

1. Open the top menu **Runtime → Run all**.
2. If Colab shows **Warning: This notebook was not authored by Google**, choose **Run anyway**. The notebook is loaded from the symplect3d repository on GitHub.
3. Keep the tab open. Cell 3 takes by far the longest.
4. At the end, if the browser asks to allow multiple file downloads, choose **Allow**.

### How to check progress

Look at the left of each cell:

| You see | Meaning |
| --- | --- |
| A spinning icon | Running. The log under the cell shows messages such as `Building`, `Compiling` or `Running`, but it can stay unchanged for several minutes. |
| A green check mark | Done. |
| A red mark or an error message | Stopped. Copy the error, or take a screenshot of it. |

### If the download does not start

The browser may block the automatic download (a blocked pop-up or multiple downloads). If Cell 4 has a green check mark but no file arrived, download the files yourself **before** you disconnect:

1. Click the **Files** (folder) icon in the left sidebar of Colab.
2. Find `/content/symplect3d_gpu_report.json` and `/content/symplect3d_gpu_report.md`. The panel usually opens in `/content`; press its refresh button if the files are not listed.
3. For each file, open the three-dots menu (⋮) and choose **Download**.

## Step 5: Check the result and share it

A successful run shows all of the following:

| Cell | What you should see |
| --- | --- |
| 1 | A table with the assigned NVIDIA GPU, then `Detected GPU(s):` |
| 2 | `PASS: Verified real NVIDIA hardware Vulkan device(s):` |
| 3 | `scripts/check_gpu_env.py: PASS`; `test result: ok.` with 13 passed (`tests/gpu.rs`), 6 passed (`tests/gpu_render.rs`) and 4 passed (`gpu::tests`); for each of the two scenes, a `parity` line beginning with `Hits` and ending with `pass=true`; finally `Cell 3 complete.` |
| 4 | The report, then `Saved JSON report to:` and `Saved Markdown report to:` |

The test counts are those of the current `main`; another version may differ. The report lists under **Pending / Unverified Items** that only the GPU tests ran. This is expected with the default settings and is not a failure.

If Cell 1 fails, no GPU is attached: check Step 1. If Colab offers to connect without a GPU, decline and try again later. Cell 2 stops on purpose if it finds only a software renderer such as `llvmpipe`; check Step 1 and run again.

**To share the result** with an AI agent or in a [GitHub Issue](https://github.com/tuzuminami/symplect3d/issues), attach or paste both `symplect3d_gpu_report.json` and `symplect3d_gpu_report.md`.

**If a cell fails**, the run stops there and the cell shows an error in red. Copy the **complete** output of that cell, from the first line to the last, and share it instead. If the failed cell is **Cell 4**, do not disconnect yet: untick `SAVE_TO_DRIVE`, tick `DOWNLOAD_FILES` and press ▶ on Cell 4 only.

## Step 6: Disconnect the runtime (important)

`Saved JSON report to:` and `Saved Markdown report to:` mean that the report is saved **on the runtime only**, which is deleted when you disconnect. First check that the files are in your downloads folder or in Google Drive. If they are not, [download them from the Files panel](#if-the-download-does-not-start), or tick `DOWNLOAD_FILES` in Cell 4 and press ▶ on Cell 4 only; you do not need to run everything again.

Once you have your copy, open **Runtime → Disconnect and delete runtime**. An idle GPU runtime keeps using Compute Units or your free quota. Closing the browser tab does not necessarily stop it.

Do this after a failed run too, once you have copied the error.

## What this guide does and does not show

This guide describes what the notebook does. It is not a record of a run: NVIDIA Vulkan support is verified only when a person runs the notebook on Google Colab and keeps the report.

## More information

- [GPU verification guide](../../docs/gpu-verification.md): what each check measures, and how to verify on macOS.
- [symplect3d README](../../README.md)
