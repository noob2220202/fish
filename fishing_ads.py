# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 광고 시스템 (시청 보상 + 등록/조회 DB 연동).

원본 fishing9.py의 "파트 3-1" 섹션은 여러 차례 AI 보조 패치로 같은 함수가
다시 정의되며 누적된 구간이었다. `log_ad_view`/`update_ad_views`는 각각
두 번 정의되어 있었는데, 두 번째 정의가 safe_encode_content 처리와
명시적 BEGIN/COMMIT/ROLLBACK 트랜잭션을 포함한 더 완전한 버전이라 그것만
남겼다 (Python은 같은 이름을 다시 def 하면 마지막 정의로 덮어써지므로
실제로도 그 버전만 쓰이고 있었음). `safe_encode_content`/`safe_decode_content`는
fishing_utils.py에 이미 있는 것과 완전히 동일한 복붙이라 제외하고
fishing_utils를 가져다 쓴다.
"""

import datetime
import random
import time

import fishing_database as database
import fishing_state as state
import fishing_utils as utils


def can_view_ad(user_id: int) -> bool:
    """광고 시청 가능 여부 확인 (2시간 쿨다운)"""
    if user_id not in state.ad_cooldowns:
        return True

    last_ad_time = state.ad_cooldowns[user_id]
    current_time = time.time()

    # 2시간 = 7200초
    return (current_time - last_ad_time) >= 7200


def get_random_ad():
    """랜덤 광고 선택"""
    if not state.ad_list:
        return None

    ad_names = list(state.ad_list.keys())
    selected_name = random.choice(ad_names)
    return selected_name, state.ad_list[selected_name]


def generate_ad_reward():
    """광고 시청 보상 생성 (코인만)"""
    amount = random.randint(500000, 1000000)  # 50만 ~ 100만 코인
    return "coin", amount, f"{amount:,}코인"


def update_ad_views(ad_name: str):
    """광고 조회수를 안전하게 업데이트"""
    try:
        safe_name = utils.safe_encode_content(ad_name)

        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                c.execute(
                    """UPDATE advertisements
                       SET total_views = total_views + 1, daily_views = daily_views + 1
                       WHERE name = ?""",
                    (safe_name,)
                )

                c.execute("COMMIT")

                # 메모리 캐시에서도 업데이트
                if safe_name in state.ad_list:
                    state.ad_list[safe_name]["total_views"] += 1
                    state.ad_list[safe_name]["daily_views"] += 1

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"광고 조회수 업데이트 오류: {e}")


def log_ad_view(user_id: int, ad_name: str, reward_type: str, reward_desc: str):
    """광고 시청 기록을 안전하게 저장"""
    try:
        safe_name = utils.safe_encode_content(ad_name)
        safe_desc = utils.safe_encode_content(reward_desc)

        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                c.execute(
                    """INSERT INTO ad_views (user_id, ad_name, reward_type, reward_amount)
                       VALUES (?, ?, ?, ?)""",
                    (user_id, safe_name, reward_type, safe_desc)
                )

                c.execute("COMMIT")

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"광고 시청 기록 저장 오류: {e}")


def update_advertisements_table():
    """advertisements 테이블을 UTF-8 안전하게 업데이트"""
    try:
        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                # 테이블 구조 확인
                c.execute("PRAGMA table_info(advertisements)")
                columns = [column[1] for column in c.fetchall()]

                # 필요한 컬럼 추가
                if 'original_chat_id' not in columns:
                    c.execute("ALTER TABLE advertisements ADD COLUMN original_chat_id INTEGER")
                    print("✅ original_chat_id 컬럼 추가 완료")

                if 'original_message_id' not in columns:
                    c.execute("ALTER TABLE advertisements ADD COLUMN original_message_id INTEGER")
                    print("✅ original_message_id 컬럼 추가 완료")

                # UTF-8 정합성 검사 및 수정
                c.execute("SELECT id, name, content FROM advertisements")
                rows = c.fetchall()

                for row in rows:
                    try:
                        ad_id, name, content = row
                        safe_name = utils.safe_encode_content(name) if name else "알 수 없는 광고"
                        safe_content = utils.safe_encode_content(content) if content else "내용 없음"

                        c.execute(
                            "UPDATE advertisements SET name = ?, content = ? WHERE id = ?",
                            (safe_name, safe_content, ad_id)
                        )
                    except Exception as row_error:
                        print(f"광고 행 {ad_id} 업데이트 오류: {row_error}")
                        continue

                c.execute("COMMIT")
                print("✅ 광고 테이블 UTF-8 정합성 검사 완료")

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"테이블 업데이트 오류: {e}")


def load_ads_from_db():
    """데이터베이스에서 광고 목록을 안전하게 로드"""
    try:
        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("""SELECT name, content, total_views, daily_views, registered_date,
                               original_chat_id, original_message_id FROM advertisements""")
            rows = c.fetchall()

            new_ad_list = {}
            for row in rows:
                try:
                    name = utils.safe_decode_content(row[0]) if row[0] else "알 수 없는 광고"
                    content = utils.safe_decode_content(row[1]) if row[1] else "내용 없음"

                    new_ad_list[name] = {
                        "content": content,
                        "total_views": row[2] if row[2] is not None else 0,
                        "daily_views": row[3] if row[3] is not None else 0,
                        "registered_date": row[4] if row[4] else datetime.datetime.now().isoformat(),
                        "original_chat_id": row[5],
                        "original_message_id": row[6]
                    }
                except Exception as decode_error:
                    print(f"광고 행 디코딩 오류: {decode_error}")
                    continue

            state.ad_list = new_ad_list

        print(f"✅ {len(state.ad_list)}개 광고 로드 완료")

    except Exception as e:
        print(f"광고 로드 오류: {e}")
        state.ad_list = {}


def save_ad_to_db(name: str, content: str, chat_id: int = None, message_id: int = None):
    """광고를 데이터베이스에 안전하게 저장 (UTF-8 지원)"""
    try:
        # 콘텐츠 안전 처리
        safe_content = utils.safe_encode_content(content)
        safe_name = utils.safe_encode_content(name)
        now_iso = datetime.datetime.now().isoformat()

        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                c.execute(
                    """INSERT OR REPLACE INTO advertisements
                       (name, content, total_views, daily_views, registered_date, original_chat_id, original_message_id)
                       VALUES (?, ?, 0, 0, ?, ?, ?)""",
                    (safe_name, safe_content, now_iso, chat_id, message_id)
                )

                c.execute("COMMIT")

                # 메모리 캐시 업데이트
                state.ad_list[safe_name] = {
                    "content": safe_content,
                    "total_views": 0,
                    "daily_views": 0,
                    "registered_date": now_iso,
                    "original_chat_id": chat_id,
                    "original_message_id": message_id
                }

                print(f"✅ 광고 '{safe_name}' 저장 완료")
                return True

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"광고 저장 오류: {e}")
        return False


def delete_ad_from_db(name: str):
    """데이터베이스에서 광고를 안전하게 삭제"""
    try:
        safe_name = utils.safe_encode_content(name)

        with database.get_db_connection() as conn:
            c = conn.cursor()
            c.execute("BEGIN")

            try:
                c.execute("DELETE FROM advertisements WHERE name = ?", (safe_name,))
                c.execute("COMMIT")

                # 메모리에서도 삭제
                if safe_name in state.ad_list:
                    del state.ad_list[safe_name]

                print(f"✅ 광고 '{safe_name}' 삭제 완료")
                return True

            except Exception as e:
                c.execute("ROLLBACK")
                raise e

    except Exception as e:
        print(f"광고 삭제 오류: {e}")
        return False
