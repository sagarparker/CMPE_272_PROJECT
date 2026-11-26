import base64
import io
from unittest.mock import patch

import pytest
from PIL import Image

from mediamesh_ml.captions import VisualDescriber, validate_description
from mediamesh_ml.config import Settings

PHOTO = "A tiger stands on grass beneath a blue sky. Its body faces left toward a low shrub."
VIDEO = (
    "A waterfall pours down dark, rocky cliffs into a shallow pool surrounded by dense "
    "green forest. A metal railing runs along a mossy slope in the foreground. As the view "
    "moves along the railing, more of the rocky stream bed and overhanging trees come into "
    "view."
)
# The description that prompted this check (one sentence per supplied still).
PER_STILL = (
    "Image 1 shows a waterfall cascading down dark, rocky cliffs into a pool below. In the "
    "foreground, a metal railing runs along a mossy, green slope that overlooks the water. "
    "Image 2 shows a view of a lush, green forest with dense trees and vegetation. A metal "
    "railing follows a path through the greenery, overlooking a rocky area with a small stream."
)


def photo(tmp_path, name="photo.png", size=(1200, 800)):
    path = tmp_path / name
    Image.new("RGB", size, "green").save(path)
    return path


def test_caption_request_is_bounded_and_contains_only_visual_inputs(tmp_path):
    image = photo(tmp_path)
    settings = Settings()

    def respond(config, prompt, *, images, max_tokens, timeout):
        assert config is settings
        assert max_tokens == 300 and timeout == 180
        assert "photograph" in prompt and "Never guess" in prompt
        with Image.open(io.BytesIO(base64.b64decode(images[0]))) as sent:
            assert max(sent.size) == 768
        return PHOTO

    with patch("mediamesh_ml.captions.complete", side_effect=respond):
        description = VisualDescriber(settings).describe([image])
    assert description.text == PHOTO
    assert description.model == settings.caption_model


@pytest.mark.parametrize("text", ["  ", "x" * 2001])
def test_invalid_caption_output_is_not_saved(tmp_path, text):
    with patch("mediamesh_ml.captions.complete", return_value=text):
        with pytest.raises(RuntimeError, match="grounding checks"):
            VisualDescriber(Settings()).describe([photo(tmp_path, size=(16, 16))])


def test_video_prompt_describes_the_whole_clip_from_ordered_stills(tmp_path):
    stills = [photo(tmp_path, f"f{i}.png", (64, 64)) for i in range(3)]

    def respond(config, prompt, *, images, max_tokens, timeout):
        assert len(images) == 3
        assert "ONE continuous video clip" in prompt
        assert "Never describe the stills one by one" in prompt
        assert "Stills supplied in order: 1 at 0.0 s, 2 at 1.5 s, 3 at 2.9 s." in prompt
        return VIDEO

    with patch("mediamesh_ml.captions.complete", side_effect=respond):
        description = VisualDescriber(Settings()).describe(stills, timestamps=[0, 1.5, 2.9])
    assert description.text == VIDEO


def test_rejected_description_gets_one_corrective_retry(tmp_path):
    stills = [photo(tmp_path, f"f{i}.png", (64, 64)) for i in range(2)]
    prompts = []

    def respond(config, prompt, **kwargs):
        prompts.append(prompt)
        return PER_STILL if len(prompts) == 1 else VIDEO

    with patch("mediamesh_ml.captions.complete", side_effect=respond):
        description = VisualDescriber(Settings()).describe(stills, timestamps=[0, 2.9])
    assert description.text == VIDEO
    assert len(prompts) == 2 and "lists individual images or frames" in prompts[1]


def test_repeatedly_ungrounded_description_is_not_saved(tmp_path):
    with patch("mediamesh_ml.captions.complete", return_value="A dog. It is probably happy."):
        with pytest.raises(RuntimeError, match="grounding checks"):
            VisualDescriber(Settings()).describe([photo(tmp_path)])


CAMERA = (
    "A large dark animal walks through a snow-covered forest. It moves from the left side "
    "of the frame toward the right, passing behind snow-laden branches. The camera remains "
    "stationary as the animal crosses the scene."
)


@pytest.mark.parametrize("text,kind", [(PHOTO, "photo"), (VIDEO, "video"), (CAMERA, "video")])
def test_grounded_descriptions_pass(text, kind):
    assert validate_description(text, kind) == []


@pytest.mark.parametrize("text,kind,problem", [
    (PER_STILL, "video", "lists individual images or frames"),
    ("The first frame shows a bear on a rock. Water flows past it. Trees line the bank.",
     "video", "lists individual images or frames"),
    ("This image shows a red fox in snow. The fox faces the left edge.", "photo",
     "refers to the media or the task"),
    ("A large bird stands in shallow water. It is likely hunting for fish.", "photo",
     "speculates"),
    ("A bison grazes in a meadow. You can hear birds singing nearby.", "photo",
     "non-visual senses"),
    ("A bird sits on a branch near Lake Tahoe. The sky above is pale blue.", "photo",
     "names a person, place, brand or species"),
    ("Here is the description: a dog runs on sand. The sea behind it is calm.", "photo",
     "preamble"),
    ("- A dog runs on sand.\n- The sea is calm.", "photo", "single paragraph"),
    ("A dog runs on sand.", "photo", "has 1 sentences instead of 2 to 4"),
])
def test_ungrounded_descriptions_are_rejected(text, kind, problem):
    assert any(problem in found for found in validate_description(text, kind))


def test_video_description_uses_stills_spread_across_the_whole_clip(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from mediamesh_ml.indexing import IndexingService

    frames = [SimpleNamespace(path=tmp_path / f"{i}.jpg", timestamp_seconds=i * 1.25)
              for i in range(8)]
    sent = {}

    class Describer:
        def describe(self, paths, *, timestamps=None):
            sent.update(paths=paths, timestamps=timestamps)
            return "described"

    source = SimpleNamespace(materialize=lambda reference: nullcontext(tmp_path / "v.mp4"))
    sampler = SimpleNamespace(extract=lambda path: nullcontext(frames))
    service = IndexingService(None, source, None, sampler, describer=Describer())
    assert service.prepare_description("assets/o/a/source/v.mp4", "video") == "described"
    # First and last sampled frames are always included, in order.
    assert sent["timestamps"] == [0.0, 2.5, 5.0, 6.25, 8.75]
    assert [p.name for p in sent["paths"]] == ["0.jpg", "2.jpg", "4.jpg", "5.jpg", "7.jpg"]


def test_ungrounded_description_falls_back_to_indexing_without_one(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from mediamesh_ml.captions import GroundingError
    from mediamesh_ml.indexing import IndexingService

    class Describer:
        def describe(self, paths, *, timestamps=None):
            raise GroundingError("Caption failed grounding checks: speculates")

    source = SimpleNamespace(materialize=lambda reference: nullcontext(tmp_path / "p.jpg"))
    service = IndexingService(None, source, None, None, describer=Describer())
    assert service.prepare_description("assets/o/a/source/p.jpg", "image") is None


def test_caption_service_errors_still_fail_the_job(tmp_path):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from mediamesh_ml.indexing import IndexingService

    class Describer:
        def describe(self, paths, *, timestamps=None):
            raise OSError("Caption service temporarily unavailable")

    source = SimpleNamespace(materialize=lambda reference: nullcontext(tmp_path / "p.jpg"))
    service = IndexingService(None, source, None, None, describer=Describer())
    with pytest.raises(OSError):
        service.prepare_description("assets/o/a/source/p.jpg", "image")
