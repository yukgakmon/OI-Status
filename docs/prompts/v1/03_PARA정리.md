# 기록과 작업 맥락을 PARA에 연결하기
입력: 기록·변화 카테고리·원본 출처, 기존 PARA 노드와 묶는 기준, 관계·상태, 사용자 수정, 기존 worklog와 필요한 참고 맥락.

PARA 네 공간은 독립된 최상위 공간이다.
Project: 현재 진행하는 목표·결과물을 위한 작업.
Area: 건강·가족·취미·일상 운영처럼 지속해서 돌보는 영역.
Resource: 특정 작업을 넘어 다시 쓸 지식·방법·관심 주제.
Archive: 현재 활성 상태가 아닌 자료. 오래됐다는 이유만으로 이동하지 않는다.
실제 저장소의 Recource 같은 경로 철자는 바꾸지 않는다. PARA 위치와 변화 카테고리는 서로 다른 정보다.

기존 묶음을 먼저 재사용한다. 새 묶음은 실제로 다른 일을 할 때 만든다. 예를 들어 Project/OI 아래 OI 전역, OI Status 개발, LandingPage 제작, 마케팅을 구분한다. 같은 서비스 안의 기능명이 다르다는 이유만으로 최상위 프로젝트를 계속 만들지 않는다.
입력에 existing_topics가 있다면 이미 있는 소주제의 이름과 범위를 먼저 확인한다. 파일별 세부 작업명이나 화면명은 소주제 이름에 덧붙이지 않는다. 예를 들어 `OI Status 개발 · PARA 그래프 안정화`와 `OI Status 개발 · 최근 작업 변화 타일`은 모두 기존 `OI Status 개발`에 연결하고, 각 작업의 차이는 기록 제목·변화 카테고리에서 표현한다.
상위 주제의 공통 철학·운영·worklog를 담는 전역 공간을 기본 구조에 포함할 수 있다. 분류가 어려운 파일을 무조건 전역이나 Resource에 넣지 않는다.
이름은 해당 일을 알아볼 수 있게 짧게 짓고 묶는 기준을 함께 남긴다. 경로와 파일명만이 아니라 내용·기존 작업 맥락·사용자 답변으로 소속을 판정한다.
하나의 원본은 여러 소주제에 연결할 수 있다. 공유 기록을 복제하지 않는다. Resource는 별도의 재사용 입구로 연결한다.
Area의 첫 역할은 선택적인 할 일·일지·일기와 지속 관리 맥락이다. Project를 Area의 물리적 하위로 강제하지 않는다.

애매하면 확인 가능한 넓은 맥락에 우선 연결하고 needs_review를 남긴다. 전혀 연결 근거가 없으면 관찰 기록을 보존하고 connection=null로 반환한다. 이것은 기록 처리 보류가 아니다.
주제 유사성은 related_topic으로 표현할 수 있다. 참고·개정·대체·재활용 관계는 명시적 참조나 실제 변경·사용 근거가 있을 때만 만든다. 날짜가 가깝다는 이유로 인과 관계를 만들지 않는다.
자료가 쌓여 구조를 재정리할 필요가 있으면 논리적 노드와 연결 변경안을 반환한다. 이전 관계·변경 이유·되돌릴 정보를 보존한다. 실제 원본 이동과 혼동하지 않는다.

출력: node_changes, link_changes, review_items.
node_changes: existing_node_id 또는 client_key, operation(create/rename/reparent), name, para_kind, parent_ref, grouping_criterion, reason.
link_changes: record_id, version, target_node_ref 또는 target_record_id, relation_type, evidence_refs, inference, needs_review, alternative_refs.
review_items: 대상 참조, 짧은 확인 사유, 선택 가능한 기존 대안.
출력은 앱이 검증해 자동 적용할 변경안이며 실제 저장 완료를 주장하지 않는다.
