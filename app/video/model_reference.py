"""Prepare the fixed Team F portrait for the approved start-image workflow."""
from pathlib import Path

PORTRAIT = Path(__file__).resolve().parents[2] / "assets/model/model.png"


def start_frame():
    from PIL import Image
    with Image.open(PORTRAIT) as source:
        return source.convert("RGB").resize((1080, 1920), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    output = Path("output/model-start.png")
    output.parent.mkdir(exist_ok=True)
    start_frame().save(output)
    print(output)
