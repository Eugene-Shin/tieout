# taxonomies

XBRL 항목 이름의 버전별 매핑표와 옛 공시용 기본 계산 관계다. 공식 택사노미에서 항목 이름과 관계만 뽑아 만들었고, 원본 파일은 싣지 않는다. 만드는 방법은 [docs/taxonomy-normalization.md](../docs/taxonomy-normalization.md)에 있다.

## 출처와 권리

- `dart_`로 시작하는 항목과 계산 관계: 금융감독원의 [DART 택사노미](https://dart.fss.or.kr/Resource/Taxonomy/ifrs/2026-01-31/dart_2026-01-31.xsd). 파일마다 `source`에 버전과 주소가 있다.
- `ifrs-full_`, `ifrs_`로 시작하는 항목: International Financial Reporting Standards Foundation의 IFRS Taxonomy. 저작권은 재단에 있고 재단의 [이용 조건](https://www.ifrs.org/content/dam/ifrs/about-us/legal-and-governance/legal-docs/taxonomy/taxonomy-terms-and-conditions.pdf)을 따른다. 상업적으로 쓰려면 재단의 허락이 필요하다.
