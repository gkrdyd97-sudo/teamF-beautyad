# Team F 고정 모델

원본은 `model.png`다. 저장소 루트에서 `uv run --locked --with pillow python -m app.video.model_reference`를 실행하면 9:16 구도를 유지한 1080×1920 시작 이미지가 `output/model-start.png`에 생성된다.

외부 업로드 승인 후 이 PNG를 Higgsfield에 한 번 등록한다. 상품마다 HITL 2 승인 목록에 해당 업로드 URL을 `model:teamf`로 연결한다. 제품 사진은 별도로 `packshot:` 또는 `element:`로 등록한다. GitHub URL은 영상 입력으로 쓸 수 없다.

기본 제작 설정에서는 생성 전에 승인된 시작 이미지의 RGB 픽셀을 기준 이미지와 대조한다. 변환된 JPEG나 다른 사진은 거부한다. 두 영상 구간에 동일한 시작 이미지를 사용하며, 생성 후 인물 일관성은 HITL 4에서 확인한다.
