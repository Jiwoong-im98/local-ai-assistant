# Hardware & Environment (Layer 3)
2026-12-10

## 확인된 사양 (spec §2.1)
| 부품 | 사양 |
|---|---|
| CPU | Intel Core i7-11800H (8C/16T) |
| GPU | NVIDIA GeForce RTX 3060 Laptop GPU, VRAM 6144 MiB, 드라이버 610.62 |
| RAM | 16GB (8GB × 2, 듀얼 채널) |
| 디스크 | C: 여유 약 291GB / 1TB (2026-12-10 확인) |
| OS | Windows 11 Home 10.0.22631 |

## 소프트웨어 (2026-12-10 확인)
| 항목 | 상태 |
|---|---|
| Python | 3.11.9 (`py -3.11`). 기본 `py`는 3.14 → 사용하지 않음 |
| Ollama | 0.40.21 |
| 설치된 모델 | exaone3.5:7.8b (4.8GB), qwen2.5vl:3b (3.2GB) |
| Git | 2.54.0 |

## 미확인 (spec §16)
- 노트북 제조사·모델명, GPU 실제 TGP, RAM 속도·최대 용량
- 장시간 부하 시 발열·성능 저하

실측 성능은 여기에 쓰지 않는다. 각 스테이지 output/의 benchmark 문서를 본다.
