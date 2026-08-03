Decimer-Segmentation - 
 - Bounding Box Coordinates (return_bboxes=True)
 - Detection Masks
 - Annotated Visualization Overlays (visualization=True)



Decimer core -

| Parameter   | Type               | Default  | What it does |
|-------------|--------------------|----------|--------------|
| image_input | str or np.ndarray  | Required | File path to an image or an image array (e.g., direct output from decimer-segmentation). |
| confidence  | bool               | False    | Set to True to receive token-by-token confidence scores. |
| hand_drawn  | bool               | False    | Set to True to use the specialized model for hand-drawn molecular structures instead of printed structures. |