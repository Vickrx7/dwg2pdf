# Plotset

Plotset is a desktop app for assembling drawing sets. Import DWG, DXF, or PDF files, arrange the sheets in the left pane, and preview the selected sheet on the right. Export the current order as one PDF book or as individual PDFs. After setup, conversion and export run locally without an account or a network connection.

## Run on Windows x64

1. Download the **Windows-x64.zip** asset for your version from the [Windows release](https://github.com/Vickrx7/dwg2pdf/releases/latest).
2. Right-click the ZIP and select **Extract All**. Choose a permanent folder in your user profile. Keep the extracted files together.
3. Double-click **Plotset.exe**. To add or update your desktop shortcut, double-click **Create Plotset Shortcut.cmd** in the same folder.

The ZIP includes Python, the Qt interface, the PDF and DXF libraries, and the LibreDWG converter. A standard Windows account can run the extracted copy offline.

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

### DWG conversion for source installations

Install GNU LibreDWG's `dwg2dxf` on your PATH, or use **Project → Select DWG converter** to locate the executable. Plotset can also use a LibreCAD build with the `dwg2dxf` command. The legacy `PLOTSET_LIBRECAD` environment variable overrides converter selection. Use **Project → Use default DWG converter** to clear a saved selection.

The Windows portable app automatically locates its bundled `LibreDWG/dwg2dxf.exe`. Plotset converts each DWG to a temporary DXF, renders populated paper-space layouts or the model space, then removes the temporary DXF. Older LibreCAD builds with only `dwg2pdf` can produce a single fit-to-page sheet in **Original colours** mode. Review external references, custom fonts and plot styles in the preview. For precisely scaled output, import a PDF plotted to scale in the originating CAD program.

## Assemble a drawing set

1. Select **Import files** and choose one or more drawings or PDFs. Each PDF page becomes a sheet. When a CAD file produces several layouts, choose the ones to include.
2. Click a sheet to inspect its preview. Drag sheets, use the arrow buttons, or apply an automatic sort to change the output order.
3. Select **Export PDF**. Choose **PDF book** for one file or **Separate PDFs** for one file per sheet.

The PDF pages used for the preview are also used for export, preserving page dimensions and vector geometry from those pages.

DWG and DXF linework, dimensions, and text plot in **Black and white** by default. For a colour set, choose **Project → CAD plot style → Original colours** before importing. Plotset remembers this choice for future imports. To update CAD sheets already in a set, choose the style, then **Apply to current CAD sheets** in the same menu. Plotset reads the original drawings again and keeps the sheet order. Imported PDFs retain their own colours.

Save a Plotset project to keep the sheet order and the rendered pages in one local file. When you reopen it, you can continue rearranging or exporting the set even if the original drawings have moved. Reimport a source drawing to pick up later changes.

## Build a stand-alone Linux folder

After installing the app from source, you can use PyInstaller to bundle the app and its Python dependencies. Run this on the Linux distribution and CPU architecture where you intend to use the bundle.

```sh
.venv/bin/python -m pip install 'pyinstaller>=6.22,<7'
.venv/bin/python -m PyInstaller --noconfirm --windowed --name Plotset --paths . plotset/__main__.py
./dist/Plotset/Plotset
```

Copy the whole `dist/Plotset` folder to run the bundled app elsewhere. It needs a Linux desktop and compatible system libraries. Install a DWG converter as described above to import DWGs from this Linux build. The stand-alone build was verified on x86-64 Debian 13.
