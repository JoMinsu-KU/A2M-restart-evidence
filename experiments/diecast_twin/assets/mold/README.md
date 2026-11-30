# 250톤급 고압 다이캐스팅 금형

`hpdc-mold-assemble.zip`은 사용자가 내려받은 jaibirphour의 **HPDC Mold Assemble** 원본입니다. `001-101-000-200.x_t`와 제작자가 제공한 참고 이미지 5개가 들어 있습니다. ZIP SHA-256은 `cc38bb5355a2e1c223649b314ca4f426c24d67e299de0f632fdc3d3f20ab1c85`입니다. 원본과 이 폴더의 파생 금형 모델은 CC BY 4.0으로 공유합니다. [원작과 저자](https://www.cadcrowd.com/3d-models/hpdc-mold-assemble) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

`mold.usdc`는 이 Parasolid 조립체를 NVIDIA HOOPS로 테셀레이션한 뒤 부품을 두 장착군으로 나눈 결과입니다. 이동 인서트, 이젝터 계통과 가이드의 소속을 기준으로 그룹을 구성했습니다. 축·단위를 바꾸고 재현용 강재·알루미늄 표면을 입혔습니다. 원래 CAD 표시색은 각 재질의 `cad:originalDisplayColor` 속성에 보존했습니다. 강종과 표면 거칠기는 외관 표현을 위한 가정입니다. 금형의 용융 유동 또는 이젝터·측면 슬라이드의 독립 운동을 역설계한 자료로 사용하지 않습니다.

| 장착 항목 | 모델 기준 |
|---|---|
| `/Mold/Fixed` | 고정측 18개 메시, 233,498개 삼각형. 몸판 장착면 X = +0.1702 m |
| `/Mold/Moving` | 가동측 93개 메시, 754,820개 삼각형. 몸판 장착면 X = −0.3102 m |
| 기계 좌표 | 미터, Z-up. 이동방향 −X, 중심 파팅면 X = 0. 원본의 닫힌 몸판 간극 0.4 mm 유지 |
| 주요 치수 | 몸판 폭 700 mm, 높이 550 mm. 사출구의 중심 Z ≈ −127.5 mm |
| 500 mm 개방 검증 | 고정측 정지, 가동측 −500 mm 이동. 개방한 양측 외접 상자 사이 최소 축방향 간격 298.916 mm |

`mount-check.json`은 두 하위 프림을 새 스테이지에 따로 참조해서 계산한 외접 상자와 면 수입니다. `open-die.jpg`는 이 USD의 양쪽 형상과 금속 재질을 독립 뷰어에서도 확인할 수 있도록 Blender CPU Cycles로 렌더링한 이미지입니다.

## 재생성

`diecast_twin`에서 실행합니다. `--isaac-root`에 `kit`와 `extscache`가 있는 Isaac Sim 설치 경로를 지정합니다. 첫 명령은 내장 HOOPS만 사용하는 헤드리스 Kit 작업입니다. 이어지는 두 Python 명령에는 `pxr`을 가져올 수 있는 Python이 필요합니다. 검증한 조합은 Isaac Sim 4.5.0 HOOPS 504.4.1 및 USD Python 26.08입니다.

```powershell
python tools/prepare_mold_cad.py assets/mold/hpdc-mold-assemble.zip --isaac-root '<isaac-root>' --output "$env:TEMP/hpdc_raw_import.usdc"
python tools/prepare_mold.py "$env:TEMP/hpdc_raw_import.usdc" assets/mold/mold.usdc
python tools/prepare_mold_verify.py assets/mold/mold.usdc --json assets/mold/mount-check.json
blender -b -t 6 --python-exit-code 1 --python tools/prepare_mold_preview.py -- assets/mold/mold.usdc assets/mold/open-die.jpg
```
