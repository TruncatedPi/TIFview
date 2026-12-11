Fix file and layer drag-and-drop, and put **Layers** first and **Channels**
second in the right-hand dock — matching Photoshop.

Download the [**TIFview 0.9.1 Windows x64 ZIP**](https://github.com/TruncatedPi/TIFview/releases/download/v0.9.1/TIFview-0.9.1-windows-x64.zip),
extract it and run **TIFview/TIFview.exe**, or rerun `setup.cmd` to update.

### What changed in 0.9.1
- **File drag-and-drop works everywhere:** Fixed `ImageView` (`QGraphicsView`)
  and the Layers panel swallowing drag-and-drop events. Dropping a TIFF or raster
  image onto the canvas or sidebar opens it; dropping an `.svg` onto an open
  image imports it as an SVG overlay; dropping a `.tifview.json` loads the
  alignment job.
- **Smoother layer drag-and-drop reordering:** Dragging a layer over the body of
  another layer row in the **Layers** list is now accepted reliably (using the
  row midpoint to drop above/below) instead of requiring a 2-pixel gap between
  rows.
- **Photoshop tab order (Layers → Channels → Vectors):** **Layers** is now
  the first tab and **Channels** is second. Opening a layered TIFF lands on
  **Layers** and loads its Photoshop layer stack automatically while keeping the
  composite preview visible. Actionable file warnings stay visible across tabs.

Validation: **784 local pytest checks pass** (`3 skipped` for unset optional
`TIFVIEW_SAMPLE` override), including new regression tests for canvas/Layers
file drops, `.svg` drop import, row-body layer drag-and-drop, and Layers-first
tab order, plus **29 checks** on the frozen local Windows executable. Also
verified end-to-end on a multi-layer CMYK + spot + vector-outline Photoshop
sample. The original source image stays untouched.


