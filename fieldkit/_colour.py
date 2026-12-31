"""A photo's pixels in sRGB, for a JPEG that carries no colour profile. ``images`` imports this and
``_avif.py`` runs it from its path, so it needs Python and Pillow only."""

from __future__ import annotations

import io
import logging

from PIL import Image

log = logging.getLogger(__name__)
# By the kind of colour a profile is for: what its pixels are handed over as, and the modes that
# can be. Any other pair (a grey picture with an RGB profile) is a mistake in the file.
_MODES = {
    "RGB": ("RGB", ("RGB", "RGBA", "RGBX", "P", "PA")),
    "GRAY": ("L", ("L", "LA", "1")),
    "CMYK": ("CMYK", ("CMYK",)),
}


def _converted(img: Image.Image, icc: bytes) -> Image.Image | None:
    """The picture in sRGB, or None when the profile is not one for its pixels."""
    # Not at the top: only a photo with a profile needs it, and Pillow can be built without.
    from PIL import ImageCms  # pylint: disable=import-outside-toplevel

    profile = ImageCms.ImageCmsProfile(io.BytesIO(icc))
    mode, takes = _MODES.get(profile.profile.xcolor_space.strip(), ("", ()))
    if img.mode not in takes:
        return None
    pixels = img if img.mode == mode else img.convert(mode)
    srgb = ImageCms.createProfile("sRGB")
    if mode != "RGB":
        return ImageCms.profileToProfile(pixels, profile, srgb, outputMode="RGB")
    # over its own pixels: a large photo is not held twice
    ImageCms.profileToProfile(pixels, profile, srgb, inPlace=True)
    return pixels


def rgb(img: Image.Image) -> Image.Image:
    """The picture as RGB, its embedded colour profile applied. Without a profile, or with one
    that cannot be used, the numbers stay as they are. May change ``img`` itself."""
    icc = img.info.get("icc_profile")
    if icc:
        try:
            done = _converted(img, icc)
            if done:
                return done
            log.info("photo colours not converted: the profile is for another kind of picture")
        except Exception as e:  # pylint: disable=broad-exception-caught
            # many types for a broken profile, ImportError without the converter: keep the photo
            log.info("photo colours not converted: %s", type(e).__name__)
    return img if img.mode == "RGB" else img.convert("RGB")
