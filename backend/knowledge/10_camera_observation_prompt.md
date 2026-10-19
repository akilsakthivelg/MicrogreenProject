# Camera observation protocol

Use when adding an image request through the current official Meta Model API image-input format.

Ask Muse to describe visible evidence only: canopy coverage, uniformity, relative height, visible leaf/stem appearance, fallen seedlings, standing water or suspicious fuzzy areas. Separate observation from inference. Compare photos only if camera position, lighting and scale are consistent. Red pigmentation may be normal; lighting and white balance affect colour. Do not claim pathogen identification or food-safety clearance. Return missing information, conservative inspections and confidence. Never create actuator commands.

This starter does not send images to the API; implement image payloads against current official documentation and test separately. A local path alone is not accessible to the remote API: backend must read image bytes and use a supported image input format.
