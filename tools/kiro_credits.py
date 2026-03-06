"""Kiro Credits 使用量查询服务（每天同步 S3 CSV 到本地）"""
import csv
import os
import time
import threading
from datetime import datetime, timedelta
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

from feishu_bot_simple.core.logger import logger
from feishu_bot_simple.core.config import IDENTITY_STORE_ID

try:
    import boto3
    from botocore.config import Config
    _boto_config = Config(max_pool_connections=25)
    _s3 = boto3.client("s3", config=_boto_config)
    _id_client = boto3.client("identitystore", config=_boto_config)
    _AWS_OK = True
except Exception:
    _AWS_OK = False

BUCKET = ""  # 你的 S3 桶名
BASE_PREFIX = ""  # S3 路径前缀，如 Q/AWSLogs/{account_id}/KiroLogs/user_report/us-east-1
MAX_DAYS = 180
CSV_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "credits_csv")
NAME_CACHE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "cache", "user_names.csv")


class KiroCreditsService:
    """每天从 S3 同步 CSV 到本地，查询时读本地文件"""

    def __init__(self):
        self._uid_to_name = {}
        self._email_to_uid = {}
        self._lock = threading.Lock()
        self._timer = None

    # ========== S3 同步 ==========

    def _sync_csv_from_s3(self):
        """把 S3 上的 CSV 同步到本地，只下载本地没有的"""
        if not _AWS_OK:
            return
        os.makedirs(CSV_DIR, exist_ok=True)

        today = datetime.now()
        dates = [today - timedelta(days=i) for i in range(MAX_DAYS)]
        downloaded = 0

        for d in dates:
            date_str = d.strftime("%Y-%m-%d")
            local_dir = os.path.join(CSV_DIR, date_str)

            # 如果本地已有这天的文件且不是今天，跳过（历史数据不会变）
            if os.path.isdir(local_dir) and date_str != today.strftime("%Y-%m-%d"):
                continue

            prefix = f"{BASE_PREFIX}/{d.strftime('%Y/%m/%d')}/00/"
            try:
                resp = _s3.list_objects_v2(Bucket=BUCKET, Prefix=prefix)
                contents = [o for o in resp.get("Contents", []) if o["Key"].endswith(".csv")]
                if not contents:
                    continue

                os.makedirs(local_dir, exist_ok=True)
                for obj in contents:
                    key = obj["Key"]
                    filename = key.split("/")[-1]
                    local_path = os.path.join(local_dir, filename)
                    _s3.download_file(BUCKET, key, local_path)
                    downloaded += 1
            except Exception as e:
                logger.warning(f"[Credits] 同步 {date_str} 失败: {e}")

        if downloaded:
            logger.info(f"[Credits] 同步完成，下载 {downloaded} 个新文件")

        # 同步完后刷新用户名映射
        self._refresh_user_names()

    def _refresh_user_names(self):
        """从本地 CSV 收集所有 uid，查询姓名和邮箱"""
        all_uids = set()
        for date_dir in os.listdir(CSV_DIR):
            dir_path = os.path.join(CSV_DIR, date_dir)
            if not os.path.isdir(dir_path):
                continue
            for f in os.listdir(dir_path):
                if not f.endswith(".csv"):
                    continue
                with open(os.path.join(dir_path, f), "r", encoding="utf-8") as fh:
                    for row in csv.DictReader(fh):
                        uid = row.get("UserId", "").strip('"')
                        if uid:
                            all_uids.add(uid)

        # 读取已有的名字缓存
        existing = {}
        if os.path.exists(NAME_CACHE):
            with open(NAME_CACHE, "r", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    existing[row["uid"]] = (row["name"], row["email"])

        # 只查新用户
        new_uids = all_uids - set(existing.keys())
        uid_to_name = {uid: info[0] for uid, info in existing.items()}
        email_to_uid = {info[1]: uid for uid, info in existing.items() if info[1]}

        if new_uids and _AWS_OK:
            logger.info(f"[Credits] 查询 {len(new_uids)} 个新用户姓名...")
            def lookup(uid):
                try:
                    resp = _id_client.describe_user(
                        IdentityStoreId=IDENTITY_STORE_ID, UserId=uid
                    )
                    name = resp.get("DisplayName") or resp.get("UserName") or uid
                    emails = resp.get("Emails", [])
                    email = emails[0]["Value"].lower() if emails else ""
                    return uid, name, email
                except Exception:
                    return uid, uid, ""

            with ThreadPoolExecutor(max_workers=20) as pool:
                for f in as_completed([pool.submit(lookup, u) for u in new_uids]):
                    uid, name, email = f.result()
                    uid_to_name[uid] = name
                    if email:
                        email_to_uid[email] = uid
                    existing[uid] = (name, email)

            # 写入名字缓存文件
            os.makedirs(os.path.dirname(NAME_CACHE), exist_ok=True)
            with open(NAME_CACHE, "w", encoding="utf-8", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["uid", "name", "email"])
                for uid, (name, email) in existing.items():
                    writer.writerow([uid, name, email])

        with self._lock:
            self._uid_to_name = uid_to_name
            self._email_to_uid = email_to_uid

    # ========== 定时同步 ==========

    def _daily_sync(self):
        """后台每天同步一次"""
        try:
            self._sync_csv_from_s3()
        except Exception as e:
            logger.error(f"[Credits] 同步异常: {e}")
        # 每6小时检查一次（S3 数据每天 UTC 00:00 生成，多查几次确保拿到）
        self._timer = threading.Timer(6 * 3600, self._daily_sync)
        self._timer.daemon = True
        self._timer.start()

    def init(self):
        """启动时调用：后台线程同步，不阻塞启动"""
        os.makedirs(CSV_DIR, exist_ok=True)
        # 先加载本地已有的用户名缓存
        self._refresh_user_names()
        # 后台线程同步 S3（不阻塞）
        t = threading.Thread(target=self._first_sync, daemon=True)
        t.start()
        logger.info("[Credits] 服务已启动（S3 数据后台同步中）")

    def _first_sync(self):
        """首次同步，完成后启动定时刷新"""
        try:
            self._sync_csv_from_s3()
        except Exception as e:
            logger.error(f"[Credits] 首次同步失败: {e}")
        # 后台定时刷新
        self._timer = threading.Timer(6 * 3600, self._daily_sync)
        self._timer.daemon = True
        self._timer.start()

    # ========== 查询 ==========

    def _read_local_data(self, days: int) -> dict:
        """从本地 CSV 读取指定天数的数据，返回 {uid: {date: credits}}"""
        # S3 数据有一天延迟，今天的数据明天才写入，所以从昨天开始算
        yesterday = datetime.now() - timedelta(days=1)
        date_range = [(yesterday - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
        result = defaultdict(lambda: defaultdict(float))

        for date_str in date_range:
            dir_path = os.path.join(CSV_DIR, date_str)
            if not os.path.isdir(dir_path):
                continue
            for f in os.listdir(dir_path):
                if not f.endswith(".csv"):
                    continue
                with open(os.path.join(dir_path, f), "r", encoding="utf-8") as fh:
                    for row in csv.DictReader(fh):
                        uid = row.get("UserId", "").strip('"')
                        credits = float(row.get("Credits_Used", 0) or 0)
                        if uid:
                            result[uid][date_str] += credits
        return dict(result)

    def _get_name(self, uid: str) -> str:
        return self._uid_to_name.get(uid, uid)

    def query(self, user_email: str = None, days: int = 7, top: int = 0) -> str:
        """查询 Credits 使用量，直接读本地文件"""
        daily_data = self._read_local_data(days)

        if not daily_data:
            return "暂无使用数据，可能数据还在同步中"

        # S3 数据有一天延迟，从昨天开始算
        yesterday = datetime.now() - timedelta(days=1)
        date_range = [(yesterday - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
        date_set = set(date_range)

        user_totals = {}
        for uid, daily in daily_data.items():
            total = sum(v for d, v in daily.items() if d in date_set)
            if total > 0:
                user_totals[uid] = total

        if not user_totals:
            return "暂无使用数据"

        ranked = sorted(user_totals.items(), key=lambda x: -x[1])

        # 查指定用户
        if user_email:
            email = user_email.lower().strip()
            # 没带 @ 的自动补公司邮箱后缀
            if "@" not in email:
                email = f"{email}@example.com"  # 替换为你的公司邮箱域名
            with self._lock:
                target_uid = self._email_to_uid.get(email)
            if not target_uid:
                return f"未找到邮箱 {user_email} 对应的用户"
            if target_uid not in user_totals:
                return f"{self._get_name(target_uid)} 最近 {days} 天没有使用记录"

            rank = next(i for i, (u, _) in enumerate(ranked, 1) if u == target_uid)
            total = user_totals[target_uid]
            daily = daily_data.get(target_uid, {})

            lines = [
                f"📊 {self._get_name(target_uid)} 最近 {days} 天 Kiro Credits",
                f"总使用量: {total:.2f}  |  排名: {rank}/{len(ranked)}",
                "",
                "每日明细:",
            ]
            for d in sorted(date_range):
                v = daily.get(d, 0)
                lines.append(f"  {d}: {v:.2f}")
            return "\n".join(lines)

        # 排行榜
        if top > 0:
            ranked = ranked[:top]

        lines = [f"📊 Kiro Credits 排行（最近 {days} 天）", ""]
        for i, (uid, total) in enumerate(ranked, 1):
            lines.append(f"{i}. {self._get_name(uid)}: {total:.2f}")

        lines.append(f"\n共 {len(user_totals)} 位活跃用户")
        return "\n".join(lines)


# 全局单例
kiro_credits_service = KiroCreditsService()


def query_kiro_credits(user_email: str = None, days: int = 7, top: int = 0) -> str:
    """工具入口函数"""
    try:
        return kiro_credits_service.query(user_email=user_email, days=days, top=top)
    except Exception as e:
        logger.error(f"[Credits] 查询失败: {e}")
        return f"查询失败: {str(e)}"
