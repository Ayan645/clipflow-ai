# ClipFlow composition requests

A composition is a validated payload on an existing `EditorialEvent`. It describes how to draw the decision made by the creative director. It does not select a graphic or interpret a screen. This example draws a callout from the current edited picture.

```json
{
  "kind": "diagram",
  "start": 4.2,
  "end": 5.9,
  "decision": "Show the visible detail",
  "reason": "Identified by the editor on the supplied plate",
  "payload": {
    "composition": {
      "version": 1,
      "event_id": "visible-detail-1",
      "graphic_type": "detail_reveal",
      "clock": "output",
      "anchor_refs": ["editor-supplied-detail"],
      "sound_ref": "detail-contact",
      "quality": "draft",
      "fallback": "omit_composition",
      "protected": [[0.10, 0.12, 0.55, 0.40]],
      "layers": [
        {
          "id": "lens",
          "kind": "group",
          "x": 0.62,
          "y": 0.66,
          "tracks": {
            "scale": [{"t": 0, "value": 0.8}, {"t": 0.38, "value": 1, "ease": "spring"}],
            "opacity": [{"t": 0, "value": 0}, {"t": 0.14, "value": 1, "ease": "bezier"}, {"t": 1.48, "value": 1}, {"t": 1.7, "value": 0}]
          }
        },
        {
          "id": "rim",
          "kind": "ellipse",
          "parent": "lens",
          "size": [0.42, 0.236],
          "color": [238, 174, 91],
          "stroke": 2,
          "shadow": 5
        },
        {
          "id": "sample",
          "kind": "sample",
          "parent": "lens",
          "size": [0.39, 0.22],
          "clip": "ellipse",
          "source_rect": [0.58, 0.33, 0.73, 0.45],
          "tracks": {
            "sample_x": [{"t": 0, "value": 0}, {"t": 1.7, "value": 0.018}]
          }
        }
      ]
    }
  }
}
```

## Agent 4 handoff

- Supply the request in `style_overrides.composition_events` when creating or applying a clip plan. Set `speech_captions_enabled: false` in that override for the captions-off pass. Preview, the graphics timeline, and the normal video render consume the same request. Campaign preservation and overlay restrictions gate the compositor. The earlier caption renderer remains separate.
- Use normalized coordinates on the **edited plate** after reframing. A source-clock event maps through the kept source segments, but its supplied screen positions still need conversion for the actual crop. The renderer preserves keyframe phase through trims. Bound a tracked graphic to its verified shot. Blank or unverified anchors should be omitted upstream. Provide protected rectangles that include faces, important source graphics, and disclosures where they could collide.
- Layer keys are local seconds after layer start, with the easing on the destination key. Supported curves are `linear`, `hold`, `in_out`, `bezier` with four handles, `overshoot` and `spring`. Combine X and Y paths with shared key times. Parent groups precede their children, child transforms are relative, and layers draw in list order. Provide a numeric depth for differential camera motion.
- Use `path` with normalized local points, optional dash length, and a `reveal` track for arrows, routes, lines, underlines and arcs. `sample` can animate its sampling rectangle with `sample_x` and `sample_y` using supplied tracking evidence. A convex destination `quad` in local layer geometry adds perspective.
- `asset` and `matte` reference caller-registered BGRA arrays. The compositor never reads asset paths or URLs. An unregistered asset omits the composition. The production style-overrides path currently exposes procedural layers and live picture samples. A trusted caller can instantiate `Compositor(events, assets)` for precomputed tracks or mattes, as in the freeze demonstration.
- A supported `sound_ref` schedules an effect when campaign rules allow it. Use `sound_contact_sec` for a reviewed visual impact measured from the original start of the composition. For example, a marker touching its target after 12 frames at 24 fps uses `0.5`. The mixer compensates for the cue's attack. The default trigger is the original event start. Trimming out that instant also removes its sound.
- Only use numbers or claims you can ground in the source. A magnifier samples real, unmodified source pixels before graphics draw. It cannot recover pixels or identify recording state beyond what the viewer can actually see.

Current controls cover rectangles, ellipse clips, raster and track mattes, native text, grouped 2.5D transforms, feathering, blur, shadows, and normal, screen, add and multiply blending. Bitmap assets retain their supplied color. This version has no generated SVG/HTML, depth map, live subject extraction, arbitrary layer shaders, temporal motion blur, or general 3D scene graph. Non-Latin text remains shaped as one line.
