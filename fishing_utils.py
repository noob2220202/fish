# -*- coding: utf-8 -*-
"""
NAGSI Fishing Bot - 의존성 없는 공용 유틸리티 함수.

다른 게임 모듈(fishing_crypto, fishing_ads, fishing_callbacks 등)이
서로를 임포트하지 않고도 공통으로 쓸 수 있는, 순수하거나 거의 순수한
헬퍼 함수만 모아둔다. 순환 임포트를 피하기 위한 모듈이므로 게임 상태나
다른 fishing_*.py 모듈을 임포트하지 않는다.
"""

import datetime
import hashlib
import os

try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False


def prefix_callback(user_id: int, data: str) -> str:
    """콜백 데이터에 사용자 ID 접두사 추가 (길이 제한 고려)"""
    try:
        # 텔레그램 callback_data는 64바이트 제한
        callback_data = f"{user_id}|{data}"

        if len(callback_data.encode('utf-8')) > 64:
            # 데이터가 너무 길면 해시값 사용
            data_hash = hashlib.md5(data.encode()).hexdigest()[:8]
            callback_data = f"{user_id}|hash_{data_hash}"

            # 해시 매핑 저장 (전역 딕셔너리 사용)
            if not hasattr(prefix_callback, 'hash_map'):
                prefix_callback.hash_map = {}
            prefix_callback.hash_map[f"{user_id}_{data_hash}"] = data

        return callback_data
    except Exception as e:
        print(f"콜백 데이터 생성 오류: {e}")
        return f"{user_id}|{data}"


def get_original_data(user_id: int, data: str) -> str:
    """해시된 데이터를 원본으로 복원"""
    try:
        if data.startswith("hash_"):
            hash_key = f"{user_id}_{data[5:]}"
            if hasattr(prefix_callback, 'hash_map') and hash_key in prefix_callback.hash_map:
                return prefix_callback.hash_map[hash_key]
        return data
    except Exception as e:
        print(f"콜백 데이터 복원 오류: {e}")
        return data


def safe_encode_content(content: str) -> str:
    """광고 콘텐츠를 안전하게 인코딩 (이모지 유지)"""
    try:
        if not isinstance(content, str):
            content = str(content)

        # UTF-8로 인코딩 후 다시 디코딩하여 유효성 검증
        encoded = content.encode('utf-8', errors='replace')
        decoded = encoded.decode('utf-8')

        return decoded
    except Exception as e:
        print(f"콘텐츠 인코딩 오류: {e}")
        return "광고 내용을 불러올 수 없습니다."


def safe_decode_content(content: str) -> str:
    """데이터베이스에서 읽은 콘텐츠를 안전하게 디코딩"""
    try:
        if not isinstance(content, str):
            return str(content)

        # 이미 올바른 UTF-8 문자열인지 확인
        content.encode('utf-8').decode('utf-8')
        return content
    except (UnicodeDecodeError, UnicodeEncodeError) as e:
        print(f"콘텐츠 디코딩 오류: {e}")
        return "광고 내용을 불러올 수 없습니다."


async def safe_send_message(context, chat_id, text, **kwargs):
    """이모지가 포함된 메시지를 안전하게 전송"""
    try:
        safe_text = safe_encode_content(text)

        # 메시지 길이 제한 확인 (텔레그램 4096자 제한)
        if len(safe_text) > 4000:
            safe_text = safe_text[:4000] + "..."

        return await context.bot.send_message(
            chat_id=chat_id,
            text=safe_text,
            **kwargs
        )
    except Exception as e:
        print(f"메시지 전송 오류: {e}")
        try:
            return await context.bot.send_message(
                chat_id=chat_id,
                text="메시지를 전송할 수 없습니다. 특수 문자나 이모지 때문일 수 있습니다."
            )
        except Exception:
            pass


def get_memory_usage_mb() -> float:
    """현재 프로세스의 메모리 사용량(MB). psutil 미설치 시 0."""
    if not PSUTIL_AVAILABLE:
        return 0
    try:
        process = psutil.Process(os.getpid())
        return round(process.memory_info().rss / 1024 / 1024, 2)
    except Exception:
        return 0


def get_system_stats() -> dict:
    """시스템 리소스 사용률 조회 (psutil 미설치 시 빈 dict)."""
    if not PSUTIL_AVAILABLE:
        return {}
    try:
        return {
            "cpu_percent": psutil.cpu_percent(interval=1),
            "memory_percent": psutil.virtual_memory().percent,
            "disk_percent": psutil.disk_usage('/').percent,
            "bot_memory_mb": get_memory_usage_mb(),
        }
    except Exception:
        return {}


def get_bot_uptime():
    """봇 가동 시간 계산"""
    if not hasattr(get_bot_uptime, 'start_time'):
        get_bot_uptime.start_time = datetime.datetime.now()

    uptime = datetime.datetime.now() - get_bot_uptime.start_time
    days = uptime.days
    hours, remainder = divmod(uptime.seconds, 3600)
    minutes, _ = divmod(remainder, 60)

    return f"{days}일 {hours}시간 {minutes}분"


def format_number(num):
    """숫자 포맷팅 (한국어)"""
    if num >= 100000000:  # 1억 이상
        return f"{num/100000000:.1f}억"
    elif num >= 10000:    # 1만 이상
        return f"{num/10000:.1f}만"
    else:
        return f"{num:,}"


def is_weekend():
    """주말 여부 확인"""
    return datetime.datetime.now().weekday() >= 5  # 5=토요일, 6=일요일


def get_time_greeting():
    """시간대별 인사말"""
    hour = datetime.datetime.now().hour
    if 6 <= hour < 12:
        return "좋은 아침입니다! 🌅"
    elif 12 <= hour < 18:
        return "좋은 오후입니다! ☀️"
    elif 18 <= hour < 22:
        return "좋은 저녁입니다! 🌆"
    else:
        return "늦은 시간이네요! 🌙"
