# Team F 고정 모델

원본은 `model.png`다. 저장소 루트에서 `uv run --locked --with pillow python -m app.video.model_reference`를 실행하면 9:16 구도를 유지한 1080×1920 시작 이미지가 `output/model-start.png`에 생성된다.

외부 업로드 승인 후 이 PNG를 Higgsfield에 한 번 등록한다. 상품마다 HITL 2 승인 목록에 해당 업로드 URL을 `model:teamf`로 연결한다. 제품 사진은 별도로 `packshot:` 또는 `element:`로 등록한다. GitHub URL은 영상 입력으로 쓸 수 없다.

기본 제작 설정에서는 생성 전에 승인된 시작 이미지의 RGB 픽셀을 기준 이미지와 대조한다. 변환된 JPEG나 다른 사진은 거부한다. 10초씩 두 구간을 생성할 때 첫 구간은 등록된 모델 사진으로 시작하고, 두 번째 구간은 첫 구간의 마지막 프레임을 이어받는다. 생성 후 인물 일관성은 HITL 4에서 확인한다.

## 등록한 사진 재사용

등록된 계정의 영구 업로드 URL을 서버 환경 변수 `TEAMF_MODEL_URL` 또는 로컬 `output/teamf-model.url`에 설정한다. 서명된 임시 PUT 주소는 사용하지 않는다. 같은 계정의 OAuth와 keyring, pillow, imageio-ffmpeg가 필요하다.

실제 서비스 구성에서 `from app.video.teamf import TeamFWorkflow`로 가져와 `TeamFWorkflow(db_path, checkpoint_path, collection=collection)`을 사용한다. 기본 Mock API는 변경하지 않는다. 분석 승인 화면은 `review.default_image_ids`를 초기 선택값으로 표시하고 사용자가 확인한 이미지 ID들을 `image_ids`로 제출한다. 모델 사진이 빠지면 승인하지 않는다. 실제 영상 제출은 별도의 대본 및 비용 승인 후에만 진행한다.
