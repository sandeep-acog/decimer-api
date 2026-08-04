Decimer-Segmentation - 
 - Bounding Box Coordinates (return_bboxes=True)
 - Detection Masks
 - Annotated Visualization Overlays (visualization=True)

## What bounding boxes and detection masks actually are

DECIMER-Segmentation is a Mask R-CNN. For every structure it finds on a page it produces three
things: a **bounding box** (where it is), a **mask** (its exact shape), and a **score** (how sure
the detector is that this is a molecule). We currently use only the cropped output and throw the
rest away.

### Bounding box — the rectangle

Four integers marking an axis-aligned rectangle around the structure, in pixels of the page image
we rendered, origin at the top-left corner.

The ordering is **`(y0, x0, y1, x1)`** — row first, then column. This is the matterport Mask R-CNN
convention and it is *not* the `(x1, y1, x2, y2)` that most drawing and PDF libraries expect.
Anything consuming these has to swap the pairs or every box lands transposed.

The numbers are only meaningful next to the page they came from. We rasterize at 200 DPI, so a box
is in 200-DPI pixel space — at a different DPI the same structure gets different numbers. To make
them portable we would either ship the page width/height alongside, or normalize to 0–1 fractions
of the page.

### Detection mask — the stencil

**A mask is not an image.** It is a boolean array the same height and width as the page, one layer
per detected structure, so the full array is `(height, width, n_structures)`. Each cell holds only
true or false — keep this pixel, or drop it. No colour, no greyscale, nothing you could look at and
read a molecule from.

The mental model is a piece of cardboard the size of the page with a hole cut in it. Lay it over
the page and one structure shows through. The cardboard carries no picture of its own; the picture
is underneath.

So three separate things are in play, and they are easy to run together:

| | What it holds |
|---|---|
| page image | real pixels — the rendered PDF page |
| mask | true/false per pixel — *where* a structure is |
| segment | the page image after the mask was applied and cropped |

The **segment** is the image, and it is what `segment_chemical_structures` already returns and what
we hand to DECIMER. The mask is the intermediate that produced it.

The difference from a box matters when structures are close together. A rectangle drawn around a
molecule that sits diagonally, or next to its caption, also swallows whatever else falls inside
those four corners — neighbouring structures, reaction arrows, the "Figure 3" label. The mask
follows the molecule instead, so none of that comes along.

It follows it loosely, though. Mask R-CNN predicts each mask at low resolution (28×28 in the
standard implementation) and stretches it up to the size of the box, so what you get is a soft
region covering the structure rather than a pixel-perfect tracing of every bond. Much tighter than
a rectangle, but with approximate edges.

That is exactly what the library does with it internally: `apply_masks` blanks out every pixel
outside the mask, then crops to the mask's tight box. The clean single-structure image DECIMER
receives is a product of the mask, not the box. So masks are already doing work for us today —
they just never leave the segmentation step.

`expand=True` (which we pass) runs `get_expanded_masks` first, dilating each mask outward before
cropping. Mask R-CNN tends to clip thin bonds and terminal atom labels at the edges, and a clipped
atom becomes a wrong SMILES rather than an obviously broken one. The expansion buys margin.

### Which of these we expose

The box, not the mask. Four integers are cheap to put in JSON and enough to draw a highlight over
the page or let a reviewer find the structure. The mask is a full-page boolean array per structure,
megabytes raw; exposing it would mean encoding it (RLE or a traced polygon) — real work for a
consumer that mostly wants to point at a location.

We pass `return_bboxes=True` and surface each box on its structure as `bbox`:

```
{"x1": 412, "y1": 208, "x2": 751, "y2": 389}
```

Named keys deliberately, so the `(y0, x0, y1, x1)` ordering can't leak out and be misread. Origin
is the top-left corner, x runs right, y runs down. The swap happens in `app/recognition.py`, which
is the only module that should know the library's conventions.

Three things make the numbers usable:

- `pages[].width` / `pages[].height` — the page image the coordinates were measured against.
- `document.dpi` — 200 for PDFs, null for images. The same structure gets different pixel
  numbers at a different DPI, so this is what makes a box reproducible.
- `bbox` is null rather than absent when unavailable, so consumers branch on one thing.

Boxes are dropped (all of them, for that page) if the count doesn't match the number of crops.
A mismatch means we can't say which box belongs to which structure, and a structure labelled with
someone else's location is worse than one with no location. The segmenter version is also checked
at load: builds predating `return_bboxes` simply report `bbox: null` instead of crashing.

Because `expand=True`, the boxes come from the *expanded* masks — so they match the crops DECIMER
actually read, and sit slightly outside the drawn structure rather than clipping it.

### One thing not to confuse

The detector's **score** is confidence that a region *is* a molecular structure. DECIMER's
token confidence is confidence that the *SMILES it read* is right. A structure can be detected
with near-certainty and still be transcribed wrongly. Our API reports the second kind; if we ever
report the first, it needs a clearly different name.



Decimer core -

| Parameter   | Type               | Default  | What it does |
|-------------|--------------------|----------|--------------|
| image_input | str or np.ndarray  | Required | File path to an image or an image array (e.g., direct output from decimer-segmentation). |
| confidence  | bool               | False    | Set to True to receive token-by-token confidence scores. |
| hand_drawn  | bool               | False    | Set to True to use the specialized model for hand-drawn molecular structures instead of printed structures. |