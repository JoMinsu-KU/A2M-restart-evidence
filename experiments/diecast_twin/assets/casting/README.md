# 주물과 러너

`shot.usdc`는 닫힌 금형 좌표계에 놓인 **두 개의 얇은 중공 하우징과 공급 러너**입니다. 좌표 원점과 방향은 `../mold/mold.usdc`와 같습니다. 원작자 모델의 `comp.png`, `comp1.png`에 보이는 테이퍼 하우징과 안쪽 보스, 얇은 벽, 끝단의 홈을 확인한 뒤 실제 제품 양형을 찾았습니다. 인용한 CAD는 jaibirphour의 *HPDC Mold Assemble*입니다. 원본 ZIP과 크레딧은 `../mold`에 있습니다. 원본에서 파생한 주물·러너·단면 자료도 CC BY 4.0으로 배포합니다. [원작](https://www.cadcrowd.com/3d-models/hpdc-mold-assemble) · [라이선스](https://creativecommons.org/licenses/by/4.0/)

| 구성 | 근거와 범위 |
|---|---|
| `Casting/Primary` | 원본 금형에 배치된 실제 `Trackhousingspikepart`의 11,406개 삼각형을 사용합니다. 연결된 폐곡면이고, 삼각망으로 계산한 내용적은 46.1024 cm³입니다. 이 값은 하우징 벽의 금속 체적입니다. |
| `Casting/Paired` | 금형의 반대편에 있는 대응 캐비티용으로 양형을 대칭 배치했습니다. 제공 CAD에서 직접 분리한 양형은 한 개입니다. 두 인상 영역의 가동측 면을 1 mm 격자로 비교했을 때 대칭 높이 차이 95백분위는 약 0.014 mm였습니다. |
| `Runner` | 중앙 공급구, 분기, 게이트, 비스킷을 연결한 추정 주물입니다. 원형 양형 데이터가 없는 부분입니다. 가동 인서트에 파인 공급 홈의 깊이를 CAD에서 얻고 파팅면을 윗면으로 삼았습니다. 주물 경계에서 절단해 제품을 이중 계상하지 않습니다. 원형 비스킷 앞면은 CAD 스프루 스프레더를 따르고, 후면은 스프레더 끝보다 10 mm 뒤인 X = +45 mm로 설정했습니다. 넘침부는 모델 범위에서 제외했습니다. |
| `FillSamples` | 공급 금속과 실제 주물 벽 내부의 대표점입니다. 근접 그래프의 최단 경로와 각 점이 대표하는 금속 체적으로 채움 표시 순서를 정합니다. 유속장이나 실측 도달 시각을 뜻하지 않습니다. |

`shot.json`에 체적·질량·투영면적·양측 인게이트 합산 단면·도출 방법을 기록했습니다. `runner_volume_m3`에는 비스킷이 포함됩니다. `projected_area_m2`는 클램프 축에 수직인 면에서 두 주물과 공급부를 합집합으로 투영한 값입니다. 질량은 알루미늄 밀도 2,680 kg/m³를 가정한 환산값입니다.

`parting-section.png`는 왼쪽부터 고정측 면의 깊이, 가동측 면의 깊이, 공칭 간격을 보여 줍니다. 진단 그림에서 밝은 영역은 추적 방향의 깊이가 큰 곳입니다. 고정측 데이터의 빈 공간에는 임의로 제품면을 채우지 않았습니다. `parting-section.npz`는 원본 축에서 변환한 Y/Z 격자의 위치와 실제 양측 깊이(mm)를 보존합니다.

`fill_samples.npz`의 `points[:, 0:3]`은 닫힌 금형 좌표계의 미터 단위 위치입니다. `component`는 0 = 공급부, 1 = 원본 주물, 2 = 대칭 주물입니다. `arrival_fraction`은 0~1 사이 누적 질량분율의 중점이고 `volume_m3`은 점별 대표 체적입니다. 같은 배열은 USD Points 프림에 `primvars:component`, `primvars:arrivalFraction`, `primvars:volumeM3`로 있습니다. 완성된 금형 안에서 원본의 배치용 양형을 별도로 숨기고 필요할 때 `/Shot/Casting` 및 `/Shot/Runner`를 참조합니다.

생산 영상의 금속 도달 시각은 별도 유동 계산 결과인 `evidence/production/cavity-flow.npz`에서 읽습니다. 이 계산은 각 표시점을 제어체적에 연결하고 시간별 충전율을 풉니다.

```powershell
python tools/prepare_casting_section.py assets/mold/mold.usdc assets/casting/parting-section.png --pitch-mm 1
python tools/prepare_casting.py assets/mold/mold.usdc assets/casting --section assets/casting/parting-section.npz
python tools/prepare_casting_verify.py assets/casting
```

작성 스크립트는 NumPy, SciPy, trimesh와 그 광선 추적 의존성 rtree, OpenCV, Pillow, OpenUSD Python 바인딩을 사용합니다. USD 및 NPZ의 재생에는 작성용 CAD 원본이 필요하지 않습니다.
