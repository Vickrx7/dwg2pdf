# Plotset

Plotset is a desktop app for assembling drawing sets. Import DWG, DXF, or PDF files, arrange the sheets in the left pane, and preview the selected sheet on the right. Export the current order as one PDF book or as individual PDFs. After setup, conversion and export run locally without an account or a network connection.

## Install and run from source

Install [Python 3.11 or newer](https://www.python.org/downloads/), open a terminal in this folder, and run the commands for your operating system. The dependency install needs Internet access. Run the app again with the final command.

**Windows (PowerShell)**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\plotset.exe
```

**macOS and Linux**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/plotset
```

On Linux, run these commands from a desktop session. Qt uses the system's display libraries as well as the Python packages installed above.

## Enable DWG import

Install a [DWG-enabled LibreCAD development build](https://github.com/LibreCAD/LibreCAD/releases/tag/continuous) for your operating system. The converter must provide the `dwg2pdf` subcommand. Some LibreCAD builds include only the DXF converter. Use the **LibreCAD** setting in Plotset to select the executable, place the executable on your `PATH`, or set `PLOTSET_LIBRECAD` before launching Plotset.

```powershell
$env:PLOTSET_LIBRECAD = 'C:\Path\To\LibreCAD\librecad.exe'
.\.venv\Scripts\plotset.exe
```

```sh
PLOTSET_LIBRECAD="/absolute/path/to/librecad" .venv/bin/plotset
```

On macOS, point to the executable inside the app bundle. On Linux, an AppImage must be executable and runnable on your system. Use the same binary you configure in Plotset to verify support with `<librecad executable> dwg2pdf --help`. PDF and DXF import work independently of LibreCAD.

DWG import uses a single fit-to-page plot per drawing. For DWGs with several named paper-space layouts, export those sheets from AutoCAD as a PDF and import that PDF. Check the preview and scale for CAD drawings that rely on external references, custom fonts, or printer-specific plot styles.

## Assemble a drawing set

1. Select **Import files** and choose one or more drawings or PDFs. Each PDF page becomes a sheet. For a DXF with paper-space layouts, choose the layouts to include.
2. Click a sheet to inspect its preview. Drag sheets, use the arrow buttons, or apply an automatic sort to change the output order.
3. Select **Export PDF**. Choose **PDF book** for one file or **Separate PDFs** for one file per sheet.

The PDF pages used for the preview are also used for export, preserving page dimensions and vector geometry from those pages.

Save a Plotset project to keep the sheet order and the rendered pages in one local file. When you reopen it, you can continue rearranging or exporting the set even if the original drawings have moved. Reimport a source drawing to pick up later changes.

## Build a stand-alone Linux folder

After installing the app from source, you can use PyInstaller to bundle the app and its Python dependencies. Run this on the Linux distribution and CPU architecture where you intend to use the bundle.

```sh
.venv/bin/python -m pip install 'pyinstaller>=6.22,<7'
.venv/bin/python -m PyInstaller --noconfirm --windowed --name Plotset --paths . plotset/__main__.py
./dist/Plotset/Plotset
```

Copy the whole `dist/Plotset` folder to run the bundled app elsewhere. It needs a Linux desktop and compatible system libraries. LibreCAD remains a separate install for DWG import. The stand-alone build was verified on x86-64 Debian 13.
