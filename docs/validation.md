# Validation record — 4 October 2026

## Supplied Photoshop file

Source: `D:\Download2\SPacificPrint\jobs\Bailey\Back 360dpi V6a (10%)spot34-wv.tif`.
The original stays in its original directory. A separate edited validation copy
is stored under ignored `validation/local/editing/`; no private TIFF is committed,
uploaded to CI or included in a release.

SHA-256 before and after loading, rendering every channel and selecting all
channels through the Qt UI:

```text
41ba62134be41a13a9b4b3748e51762d73741d5c05ac8cefb62176edaf75b05b
```

The immutable decoded array also remained unchanged after rendering.

| Item | Observation | Status |
|---|---|---|
| Primary image | 1228 × 781, unsigned 8-bit, 9 samples | Decoded and displayed |
| Image encoding | LZW, interleaved, IBM PC/little endian | Verified on this file |
| Process channels | Cyan, Magenta, Yellow, Black | Names/order match Photoshop screenshot |
| Extra 0 | Transparency, TIFF associated alpha, DisplayInfo mode 1 | Distinguished from spots |
| Extra 1–4 | w-front, v-front, w-back, v-all, DisplayInfo mode 2 | Names/order match Photoshop screenshot |
| Solidity | 2%, 2%, 2%, 5% | Read from resource 1077; channel-dialog comparison pending |
| Preview colours | HSB resource components retained; converted for overlays | Read and displayed; Photoshop-dialog comparison pending |
| Pyramid | One 614 × 391 reduction with 9 samples in a SubIFD | Full-resolution parent used; reduction not listed as channels |
| Layers | ImageSourceData present, about 6.5 MiB | Detected; layer pixels not rendered |
| ICC | Embedded CMYK profile, 557168 bytes | Composite conversion to sRGB succeeds |
| Source integrity | Same source hash before/after | Verified |

The supplied Channels-panel thumbnail patterns agree qualitatively with the
generated grayscale views: patterned w-front, small bars on v-front, rectangles
and hearts on w-back, and a mostly uniform dark v-all. This comparison is limited
by thumbnail resolution and does **not** establish per-pixel equality with
Photoshop. The Layers-panel screenshot provides context for the saved composite;
the prototype does not interpret its layer visibility or adjustment layers.

Generated local artifacts are in `validation/local/bailey/`:

- `report.json`: inventory, timings, metadata and source integrity results.
- `channels.png`: contact sheet of composite and all nine stored sample views.
- `sample-0.png` through `sample-8.png`: full-size grayscale channel displays.
- `viewer-composite.png` and `viewer-w-back.png`: actual offscreen Qt UI renders.
- `composite.png`: ICC-converted inspection preview.

These are reference artifacts, not production printing files. Recorded decode
time was approximately 0.08 seconds on this machine, excluding Python startup
and GUI startup; this is not a large-file benchmark.

The native Windows Qt platform was also checked with the supplied file: the
window was visible and exposed, selecting **w-back** displayed a 1228 × 781
pixel image, and the **100%** action showed actual pixels. Gesture checks confirmed
left-button drag panning and mouse-wheel zoom around the pointer. This verifies
the image viewport and navigation rather than only the channel inventory.
The local native screenshot is `validation/local/bailey/viewer-w-back-windows.png`.

## Automated fixtures

The suite checks byte-exact sample retention through 8/16-bit TIFF decode with
uncompressed, LZW, ZIP/Deflate (including Adobe tag 8) and PackBits, both byte orders, and both pixel
orders. It also checks Unicode names, legacy/current DisplayInfo, spot vs alpha
vs transparency, metadata-count mismatches, malformed metadata, name-only
unknowns, premultiplied RGB/CMYK, fixed 16-bit display scaling, orientation,
palettes, pyramids, ICC conversion, common formats and UI selection/zoom.

An opt-in test reads the supplied real TIFF using `TIFVIEW_SAMPLE`; it compares
the expected inventory and saved channel samples to each preview, and checks
source integrity. This confirms the implementation's raw-sample display path,
not independent Photoshop pixel values.

## Remaining Photoshop validation

1. Open the exact sample in Photoshop. Select each spot alone and view at 100%
   without a colour overlay. Compare its full mask against the corresponding
   `sample-5.png` through `sample-8.png`, including edges and intermediate tones.
2. At several shared coordinates, record Photoshop channel values/ink percentages
   and compare with the viewer's raw-value hover inspector. Confirm black=ink
   polarity. Use the same original file without resaving it between comparisons.
3. Open each spot's Channel Options to compare channel type, colour and solidity.
4. Compare the composite under equivalent colour-management settings. Document
   Photoshop's monitor/proof settings; this prototype targets sRGB only.
5. Supply Photoshop-generated RGB+spots, CMYK+spots without transparency, and
   16-bit+spots examples. Generate variants with None/ZIP image compression,
   per-channel storage, Macintosh byte order, and ZIP layer compression. Generated
   codec fixtures already pass, but these real Photoshop save variants remain
   unverified. BigTIFF and very large production files need their own checks.

## Pixel-edit and save validation

Local validation paints an ellipse, box, line and `TIFview TEST` text into
**w-back**. Exact undo/redo restores each previous/next native array. The exported
`validation/local/editing/Bailey-w-back-edited-test.tif` is reopened and checked:

- All nine native sample planes match the edited in-memory document exactly;
  only w-back differs from the source. The other eight planes stay unchanged.
- Channel names/types, preview colours and solidity remain unchanged. Photoshop
  resource blocks are identical except the removed cached thumbnail (1036).
- ICC profile and the 6,853,704-byte Photoshop layer block are byte-identical.
  Original RLE layer compression and unknown layer tags are retained.
- 360 dpi, associated transparency, 8-bit samples, LZW image compression,
  interleaved samples, IBM-PC byte order and classic TIFF are verified.
- A 614 × 391, nine-channel pyramid is rebuilt from the edited pixels.
- Original SHA-256 remains the value recorded above.

The same directory contains `w-back-edited.png`, `viewer-edited.png`,
`save-settings.png` and `report.json`. These are local validation artifacts;
the TIFF deliberately contains test marks in a spot channel.

Automated synthetic tests additionally cover native 16-bit edits, all eight
orientations, clipping, antialiased edges, filled/outline shapes, CMYK shade
polarity, coupled associated-alpha edits, history limits/save checkpoints,
layer-retention restrictions, odd-sized pyramids, cached-thumbnail removal,
external source changes and original/hardlink protection. A GUI test draws
with actual mouse events, uses keyboard undo/redo and saves via the worker.
The packaged executable paints all four tools and saves/reopens a layered
RGB+spot fixture without a Python installation.

The user subsequently confirmed the edited TIFFs work in **Photoshop and
PrintExp (Hosonsoft) for a Refinecolor 6090**, and that the portable app installed
and worked on another computer. Independent pixel measurements, exact application
versions and testing of other TIFF variants are still not recorded. For more files, open
the edited validation copy in Photoshop, compare w-back at 100%, inspect the
other channels and original layers, and check channel options/solidity and
360 dpi. Then import that same copy into the target RIP and verify spot mapping,
resolution and the edited mask. The user identified the target as **PrintExp
(Hosonsoft) for the Refinecolor 6090**; the installed PrintExp version is still
unknown. The [manufacturer's 6090 specification](https://www.refinecolor.com/refinecolor-6090-a1-uv-flatbed-printer-optional-ccd-visual-positioning-system.html)
lists PrintExp and CMYK+W+V, but does not document the TIFF/channel export details
needed to prove this copy's compatibility. Keep the existing spot names and
compare original/edited files using the same PrintExp job settings.
The internal read-back checks alone do not establish compatibility with every RIP/configuration.

## Spot management (v0.3.0)

Create/duplicate/delete/reorder/properties support native 8/16-bit channels and
mixed pixel/structural undo/redo. The 203 local checks include channel IDs,
alternate colours, halftones, Unicode names, alpha/transparency identity through
index shifts, bounded history, GUI selection/visibility and layer dependencies.
The portable executable check repeats the complete changed-layout save path.
Plain grayscale/RGB/RGBA sources can gain a first spot, and deleting the last
spot restores valid single-channel grayscale storage and pyramid dimensions.

Two private sample copies are in ignored `validation/local/spot-management/`:

- `Bailey-spot-reorder-test.tif`: spots are now `w-back`, `w-front`, `v-front`,
  `v-all`. Each native plane and its Photoshop records follow that order.
- `Lion-spot-duplicate-test.tif`: a copy of the native white mask is first,
  followed by the original. A blank mask was also created and deleted to exercise
  those operations. Structural history used about 42 MiB, without whole-image
  history snapshots.

Read-back verifies every output sample. Process/transparency/alpha pixels,
ICC and opaque layer bytes stayed unchanged; both original file hashes stayed
unchanged. The copies use LZW/interleaved/IBM-PC classic TIFF with rebuilt
pyramids. **Independent Photoshop and PrintExp tests of these new channel
layouts remain pending.** Existing pixel-edited TIFFs were previously confirmed
by the user; that confirmation does not cover newly created/reordered spots.
Open these copies in Photoshop, compare mask/name/sequence/solidity and layers,
then check PrintExp's channel mapping using the same RIP job settings.

## TIFF save and incomplete-file fixes (v0.3.1)

A newly supplied Photoshop RGB TIFF reproduced the save failure after adding
a spot. Its full-resolution image has 1318 × 2063 pixels and five samples,
two named spots, 600 dpi and one reduced SubIFD. A second top-level directory
contains only the Content Credentials tag 52545, type 7, with no image pixels.
This metadata directory was incorrectly counted as another independent image.

After the fix, a new spot saved and reopened in about 0.42 seconds. Read-back
verified all five existing native planes, the new empty mask, channel names/types,
600 dpi and a rebuilt pyramid. A Qt check also created and painted a new spot,
verified its displayed pixels, saved asynchronously and checked every output
sample. The source hash stayed unchanged. Private TIFFs, reports and the save
dialog screenshot remain in ignored `validation/local/bugfixes/`.

At v0.3.1, the count-based layer check rejected this source's extra blending
records and required an explicit merged save without layers after adding a
spot. The v0.3.2 investigation below establishes that those records are neutral
defaults. Content Credentials are omitted from rewritten copies and
the dialog explains why. Their signatures are not parsed or independently
validated. Unknown directories and genuinely additional images still block saving.

The local suite passes 227 tests, including empty TIFF errors, failed demo-write
cleanup, credential-only directories and independent-image protection. The
frozen Windows executable passes the existing GUI/edit/save smoke check plus
the same workflow on a generated fixture with a final credential-only directory.
The local header-only demo was recreated and its native channel pixels verified.
Photoshop/PrintExp validation of the new saved sample remains pending.

## Preserve neutral layer blending records (v0.3.2)

The same RGB source has three layers. Each contains five blending-range records
(composite plus four channel entries) even though the image is RGB. Every entry
is exactly `0000ffff0000ffff`: neutral source/destination black/white defaults.
The previous check rejected their count without examining their values. No layer
pixels or known blending restrictions refer to the document's spot samples.

The scanner now accepts neutral extra records while still rejecting custom extra
ranges, embedded extra-channel dependencies and malformed/unsupported data.
A separate private copy adds and paints a new spot while retaining the entire
10,532,480-byte original layer block verbatim. Every native output sample, the
existing process/spot pixels, 600 dpi and rebuilt pyramid are checked; the source
hash stays unchanged. Original layer names are Layer 0, Generative Expand and
Rectangle 1. Private TIFF/report artifacts remain in `validation/local/bugfixes/`.

Regression tests cover neutral/custom extra ranges in both layer byte orders,
later unsafe blocks, mixed spot operations and 8/16-bit saves with unchanged
layer bytes; the local suite passes 258 tests. The save-dialog integration check
also confirms layer retention remains selected after creating a spot. The
packaged smoke fixture now includes these neutral extra records
so the actual executable must retain them through its changed-channel save.
Photoshop/PrintExp comparison of this new layered copy remains pending.

## Large-image performance update

A user-supplied 112.8 MiB TIFF with 3189 × 4606 pixels (84 MiB native samples,
CMYK, associated transparency and one spot) reproduced the reported latency.
On this PC, decoding/ICC setup took about 0.23 seconds, while the previous
renderer took 1.03 seconds for a spot and 5.90 seconds for the composite.
Composite rendering temporarily allocated about 1121 MiB and process RAM
reached about 1298 MiB. More limited RAM on the shop PC could amplify that cost.

Direct grayscale selection measured about 0.105 seconds and revisiting a cached
channel about 0.026 seconds on the same PC. Irrelevant checkbox changes took
about 0.0003 seconds. Bounded render bands reduced composite temporary memory
to tens of MiB while keeping every full-resolution output pixel equal to the
previous renderer. The UI additionally uses a fitted screen-sized colour
preview and background jobs; full resolution is requested on zoom/100%.
These local measurements are not a benchmark of the shop PC.

Final GUI measurements on this PC: open to first fitted composite 0.441 seconds,
first spot selection 0.104 seconds, cached switch with repaint 0.034 seconds,
fitted composite checkbox change 0.195 seconds, and fitted white overlay 0.223
seconds. The first 100% full-resolution composite took 4.15 seconds in the
background. Peak GUI process RAM through the sequence was about 347 MiB.
The fitted preview does not replace native image data; the 100% composite and
full-resolution grayscale hashes matched the previous renderer exactly.

Source hashes/native arrays stayed unchanged. The local profiles and screenshots
are in ignored `validation/local/performance/`; private printing files are not
bundled or uploaded. Tests exhaust all 65536 16-bit grayscale values and compare
single-band/many-band colour previews with ICC, transparency and spot overlays.
GUI regressions cover cached pixels after paint/undo, latest-view cancellation,
load races, close cancellation and fitted/full-resolution coordinate mapping.

Reference annotation objects, sidecars and annotated PNG/PDF export remain
planned. Current drawing tools burn pixels into the selected channel and save
them to a separate TIFF; undo history is not persisted.

## Layer inspection and saved stack changes (v0.4.0)

The Layers tab lists Photoshop records top first and displays available cached
layer pixels at their original canvas position. Supported visibility/order
changes update native process/transparency samples and retain the compressed
layer pixels, masks, names and opaque records. Spot and saved-alpha planes remain
separate and unchanged by layer operations. Undo/redo restores layer state,
primary pixels and any generated transparency channel together.

On the private `Frankie ID card.tif`, the two visible layer records reproduce the
existing primary RGB pixels exactly. Copies hiding Generative Expand and moving
Layer 0 above it reopened with exactly the intended native samples. Both spot
masks retained every native value; each original compressed layer chunk remained
byte-for-byte intact. Hiding Generative Expand added genuine unassociated TIFF
transparency. Undo restored all original pixels and the original channel layout.
The original source SHA-256 remained unchanged. These copies and the GUI screenshot
are in ignored `validation/local/layers/`; none are bundled or uploaded.

The Bailey sample has a visible clipped adjustment layer, and the large Lion
sample has a feathered mask. Those features are identified as unsupported for
recomposition. Their saved TIFF composite remains available, and individual
cached raster layers can be inspected with appearance notes. Hidden unsupported
records are retained; visible unsupported features block relevant operations,
while groups block recomposition even when hidden. A supported baseline must
match the original native composite before an edit is accepted.

Synthetic tests cover 8/16-bit native RGB/CMYK/grayscale samples, all supported
layer compression modes, masks and opacity, TIFF orientation, caches, displayed
Qt pixels, visibility/order, mixed channel/layer undo, source protection and
stale-preview races. Save tests also use an independent psdtags parser and
pyramid-averaging oracle; conflicting ExtraSamples association and forged stale
merged-pixel proofs are rejected. The portable executable check exercises the
same layer panel, worker, recomposition, undo and save/reopen paths.

The common-format fixes made during integration are retained: PNG/JPEG DPI,
EXIF-rotated resolution, PNG colour-key transparency, and unified image-size
limits. Their import/export regressions run alongside the layer tests.

On 2026-10-04, the user confirmed that both the visibility and reordered layer
test copies look correct in **Photoshop**. This is visual validation of these
two sample copies; no independent per-pixel Photoshop measurements were recorded.
The user subsequently validated both copies in **PrintExp on the shop PC** and
reported that everything looks good. The new layer visibility/order sample
workflow therefore has user validation in both Photoshop and PrintExp for the
Refinecolor 6090. The installed application versions were not recorded; this
result covers these test copies rather than every Photoshop TIFF variant.

## Large layer undo and compositing fix (v0.4.3)

A private 7200 x 2160, 8-bit CMYK sample contains 89 MiB of decoded samples,
associated transparency, one white spot and two raster layers. Hiding the lower
layer reproduced the 128 MiB undo error in v0.4.2 after 23.75 seconds here.
The before/after merged rectangle alone exceeded the history budget.

Layer history now stores lossless, self-inverse compressed native differences
in row bands. The existing 128 MiB history cap, atomic rejection, stable channel
identities and chronological mixed undo/redo remain in place. The compositor
uses interval views rather than cartesian-index copies, bounded uint32 bands
for associated transparency, and direct native samples for a single visible
layer. The original supported-stack baseline must still match the saved TIFF.

Hiding each layer succeeds: the first edit took 10.48 seconds including the
baseline check, the later edit 4.07 seconds. Undo/redo took 0.19-0.36 seconds.
The history records occupied 904655 and 715355 bytes. These are local timings,
not shop-PC measurements. Both resulting copies reopen with exact native
merged samples, unchanged white spot samples and ICC profile, original
compressed layer channel bytes, and the requested visibility flags. Exact
undo/redo and the unchanged source SHA-256 were checked. Private images,
UI captures and reports remain under ignored validation/local/shop-local/.
Photoshop/PrintExp validation of these new copies has not yet been recorded.

Synthetic regressions exercise a merged rectangle much larger than its allowed
history budget, exact 8/16-bit restoration, rotated TIFF orientation, mixed spot
painting and compressed layer undo, and independent single-layer mask/opacity
oracles across band boundaries and odd preview strides. Existing atomic limit
rejection, history eviction, source protection and TIFF-save checks remain.


## Basic vectors and SVG alignment (v0.5.0)

The supplied RGB 600-DPI TIFF contains a hidden solid rectangle with zero cached
raster bounds. Its path and stroke descriptors specify a red, 1 mm outside stroke
with fill disabled. The new bounded interpreter identifies this subset and
renders it from geometry. Private visible/reordered copies are saved under
ignored validation/local/vectors/. Native saved pixels, every unchanged spot/
alpha plane, original layer records (except hidden flags), original compressed
channel bytes, and unchanged source SHA-256 are checked. The private preview,
copies and report are not tracked. Photoshop/PrintExp checks of these **new**
vector copies are pending; earlier raster-layer validation does not cover them.

Synthetic coverage checks exercise RGB/CMYK 8/16-bit shapes without cached
pixels, both Photoshop byte orders, physical stroke widths and outside/inside/
centre alignment, malformed descriptor limits, native mismatch rejection,
vector preservation, spots and exact undo/redo. SVG tests compare the displayed
and exported pixels for rotation, non-square DPI, viewport offsets, differing
aspect ratios and stretching. Absolute units, rotated TIFF DPI, self-contained
job round trips, checksum mismatch rejection, UI alignment undo/redo and source
protection are verified. Unsupported clipping/cropped geometry and malformed
paths/transforms are rejected before Qt silently renders a partial document.
The frozen executable check exercises actual Qt SVG import/alignment, job and
vector export, and a native 16-bit solid shape without raster pixels.

No real TIFF/SVG pair, cutter, or imported-SVG TIFF rasterization has been
validated. The imported SVG remains a separate vector overlay/export. Some
already-visible Photoshop vector stacks will fail the exact native baseline
check because of antialiasing or other unmodelled settings; they remain blocked
from layer edits rather than receiving an approximate replacement silently.


## Expanded canvas for larger SVG imports (v0.6.0)

Synthetic checks cover transparent/white padding, no-ink spot borders, empty
saved selections, genuine generated alpha and existing associated/unassociated
transparency, native RGB/CMYK/grayscale 8/16-bit pixels, all eight orientations,
unchanged DPI, exact mixed undo/redo and saved-copy readback. Other checks cover
raster-layer coordinate changes with original compressed chunks, explicit merged
export for vector dependencies, rejection of unattested dimensions, negative
SVG/stroke bounds and import expand/keep/cancel choices. A large expansion fits
a small history budget without retaining full pixel snapshots. The portable
executable check covers canvas growth, retained rasters, save/readback and undo.

A private 7200 x 2160 CMYK sample was expanded to 7300 x 2260 with a 50-pixel
transparent border. Original samples remain exact in the shifted region; white
spot padding has no ink, the two raster rectangles move by 50 pixels, and their
compressed channel bytes remain unchanged. Native save/reopen and exact undo/
redo pass; the original source SHA-256 is unchanged. The operation took about
12.9 seconds locally including verification, with a roughly 3.8 MiB history
record. The copy/report stay under ignored validation/local/canvas/.
Photoshop/PrintExp validation of this **new expanded copy** is pending, as is
validation with the user's actual larger TIFF/SVG pair.

Expanded TIFF copies also update standard XMP TIFF/Exif pixel dimensions in
attributes or elements, retaining other properties and namespace prefixes.
This avoids stale original dimensions in the supplied Photoshop TIFF metadata.


## Real SVG/TIFF pair and absolute geometry units (v0.6.1)

A supplied grayscale TIFF (4260 x 1663, 8-bit, 720 DPI, one ordinary raster
layer) was paired with a 151 x 59.5 mm SVG with a mirrored path, negative
viewBox origin and a 0.05mm stroke. Qt SVG ignored the stroke unit suffix.
The correction resolves absolute shape/stroke lengths to SVG/CSS user units
before measuring, rendering, saving a job and exporting. Physical viewport,
path coordinates and the reflection are retained. Independent synthetic tests
cover equivalent mm/cm/in/pt/pc/px lengths, inherited/inline paint settings,
dash offsets/lists, opaque metadata, explicit unresolved-length rejection and
stroke-inclusive canvas bounds. The portable executable also checks an absolute
stroke width from the frozen Qt SVG runtime.

The corrected page is 4286 x 1693 (151.201 x 59.725 mm at 720 DPI). Separate
keep-position and centred TIFF copies have exact original gray pixels, genuine
unassociated transparent padding, unchanged ICC/DPI, retained raster records
with translated bounds and identical compressed layer channel bytes. Native
save/readback, exact canvas undo/redo and embedded alignment-job round trips
pass. Displayed and exported SVG pixels compare exactly. Original TIFF and
SVG hashes remain unchanged. Private copies, jobs, SVG exports, screenshots
and a report stay under ignored validation/local/. Photoshop, PrintExp and
cutter validation of these new files remains pending. The full local suite
passes 651 checks including the private samples.


## Explicit canvas growth and saved SVG layers (v0.7.0)

New regressions exercise all nine anchors, independent edges, pixel/mm conversion,
non-square DPI, the transparent default and rejection of smaller canvases. SVG
pixel-layer checks span RGB/CMYK/Gray/WhiteIsZero, 8/16-bit samples, files with and
without existing layers, associated/unassociated transparency, untouched spots,
independent psdtags reads, Unicode names, preserved source records/chunks, native
copy readback, mixed spot/canvas/layer undo, reorder/hide/reopen and failed-operation
atomicity. The GUI save path verifies that the add/omit/cancel choice cannot
silently drop an overlay. Frozen checks add a real SVG raster layer, save/reopen
it and exercise its history alongside the canvas dialog.

The supplied 4260 x 1663 grayscale 720-DPI sample was expanded with approximately
2 mm left/right and 1 mm top/bottom (whole-pixel rounding), to 4374 x 1719. Its
outline SVG was centred and rendered through the document ICC into a second
raster layer. The TIFF keeps Layer 1 plus 3mm_plate_outline. Source compressed
layer bytes are exact; hiding the new layer restores all original image pixels.
Saved native samples, undo/redo and unchanged TIFF/SVG hashes pass. Layer creation
took about 1.9 seconds locally. Copies and screenshots stay in ignored
validation/local/svg-layers/. Photoshop/PrintExp validation of these new layered
copies is pending.

The complete local suite passes 688 tests, including the private samples.

## Review regressions (v0.7.1)

Sixteen synthetic regressions cover centred overhang on each edge, unchanged
source pixels and SVG/image alignment through undo/redo; generated layers plus
white and subsequent transparent padding, explicit merged export and undo;
chronological mixed SVG/canvas history with cross-history redo invalidation;
saved-job image binding with and without left/top offsets and TIFF-only saving;
lazy baseline inventory across preserved/unsupported canvas undo; known SVG
preflight limits, saved copies without out-of-canvas overlays; fractional fxrp
coordinates across multiple growth operations and byte-verified saving; and
normalization growth beyond the SVG byte limit.

The full local suite passes 704 tests including private samples. A further
105 UI/vector regressions pass after the final fractional-coordinate dirty-state
adjustment. The Windows executable retains version metadata and packaged checks.

## Drawing onto new pixel layers (v0.8.0)

The complete local suite passes 773 tests, including private samples. New drawing
coverage spans Box/Ellipse/Line/Text, 8/16-bit RGB/CMYK/Gray/WhiteIsZero, layered
and unlayered sources, exact undo/redo, visibility/order and independent saved
layer reads. A synthetic linear RGB ICC profile verifies that both RGB tuples
and QColor inputs convert middle gray to native value 55 instead of 128, and
16-bit conversion scales that result correctly. Invalid ICC conversion leaves
the document unchanged and reports an error. Drawing while an individual layer
is selected returns the viewer to the composite and displays the new pixels.

The packaged check now creates a drawn layer after SVG import and canvas growth,
verifies visible green pixels and untouched spot/selection planes, saves and
reopens a layered TIFF, and checks undo/redo. Photoshop/PrintExp validation of
this new drawing workflow remains pending.

## Reliability, real-file fixes and Photoshop-style UI (v0.9.0)

The full local pytest suite passes **782 tests** (3 optional private single-file
checks skipped when `TIFVIEW_SAMPLE` is unset), including dedicated Pass 1
regression coverage (`tests/test_pass1_fixes.py`) and Pass 2 UI/interaction
coverage (`tests/test_pass2_ui.py`), following earlier Pass 1 workflow validation
across 14 real print `.tif` and 10 real `.svg` files. Verified behaviors include
queued saving during active previews, source timestamp-change confirmation prompts,
CMYK soft-alpha baseline matching and canvas expansion, preserving generated
layers across repeated canvas growth on unlayered TIFFs, atomic `Flatten to single
layer` + undo/redo, Inkscape/class-style SVG normalization, Photoshop-style dock
layout, Spacebar temporary pan, direct SVG canvas drag (`Center` / `Fit inside`),
layer thumbnails, checkbox isolation toggle, and single-step stack reordering.

The frozen Windows executable passes all **29 packaged checks**, including main
menu/tool-strip layout, enabled Save availability while previews render, and
Layers panel isolation/thumbnail checks. Photoshop and PrintExp verification for
newly flattened, expanded, and drawn-layer copies remains pending in this trial.

## Drag-and-drop and Photoshop tab order (v0.9.1)

The full local pytest suite passes **784 tests** (`3 skipped` when optional
`TIFVIEW_SAMPLE` is unset), including new regression tests covering file
drag-and-drop onto `ImageView.viewport()` and `_LayerTree.viewport()`, `.svg`
overlay import on drop, internal layer reordering when dropping onto a row body,
and the Layers → Channels → Vectors tab order with automatic background layer
loading on open. End-to-end checks on a local multi-layer CMYK + spot + vector
outline sample (`validation/local/1.5inch token1.tif`) confirmed canvas drop
opening, all layer toggles, layer drag-drop reordering, Channels inspection, and
verified layered TIFF saving. The frozen Windows executable passes all **29
packaged checks** including the updated tab order and viewport drop acceptance.
