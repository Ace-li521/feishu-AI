"""值班表管理 - 工作日轮转"""
import json
from datetime import datetime, timedelta
from feishu_bot_simple.core.logger import logger


class ScheduleManager:
    """值班表管理器 - 按工作日轮转"""
    
    def __init__(self, schedule_path: str):
        self.schedule_path = schedule_path
        self.schedule = self._load_schedule()
    
    def _load_schedule(self) -> dict:
        try:
            with open(self.schedule_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"[Schedule] 加载失败: {e}")
            return {}
    
    def _count_workdays(self, start_date: datetime, end_date: datetime) -> int:
        """计算两个日期之间的工作日数（不含 start_date 当天）"""
        days = 0
        current = start_date + timedelta(days=1)
        while current <= end_date:
            if current.weekday() < 5:  # 周一到周五
                days += 1
            current += timedelta(days=1)
        return days

    def _get_group_index(self, date_str: str) -> int:
        """根据日期计算当天是第几组值班（0-based）"""
        groups = self.schedule.get("groups", [])
        if not groups:
            return -1
        
        start_str = self.schedule.get("rotation_start", "")
        if not start_str:
            return -1
        
        start_date = datetime.strptime(start_str, "%Y-%m-%d")
        target_date = datetime.strptime(date_str, "%Y-%m-%d")
        
        # 周末不值班
        if target_date.weekday() >= 5:
            return -1
        
        # 计算 start_date 到 target_date 之间的工作日数（含两端）
        if target_date >= start_date:
            workdays = 0
            current = start_date
            while current <= target_date:
                if current.weekday() < 5:
                    workdays += 1
                current += timedelta(days=1)
            # start_date 本身是第 0 组，所以 workdays - 1
            index = (workdays - 1) % len(groups)
        else:
            workdays = 0
            current = target_date
            while current < start_date:
                if current.weekday() < 5:
                    workdays += 1
                current += timedelta(days=1)
            index = (-workdays) % len(groups)
        
        return index
    
    def get_oncall_persons(self, date: str = None, shift: str = None) -> dict:
        """获取值班人员"""
        if not date:
            date = datetime.now().strftime("%Y-%m-%d")
        
        if not shift:
            hour = datetime.now().hour
            shifts = self.schedule.get("shifts", {})
            morning_end = shifts.get("morning", {}).get("end", 20)
            shift = "morning" if hour < morning_end else "evening"
        
        groups = self.schedule.get("groups", [])
        index = self._get_group_index(date)
        
        if index < 0 or not groups:
            return {
                "date": date,
                "shift": shift,
                "shift_label": "白班" if shift == "morning" else "夜班",
                "persons": [],
                "message": "周末不值班" if datetime.strptime(date, "%Y-%m-%d").weekday() >= 5 else "值班表未配置"
            }
        
        group = groups[index]
        
        # 检查当天是否有替班覆盖
        overrides = self.schedule.get("overrides", {})
        day_override = overrides.get(date, {})
        
        morning_person = day_override.get("morning") or group.get("morning", {})
        evening_person = day_override.get("evening") or group.get("evening", {})
        person = morning_person if shift == "morning" else evening_person
        
        result = {
            "date": date,
            "shift": shift,
            "shift_label": "白班(10:00-20:00)" if shift == "morning" else "夜班(20:00-24:00)",
            "current_person": person,
            "all_today": {
                "morning": morning_person,
                "evening": evening_person
            },
            "persons": [person] if person else []
        }
        if day_override:
            result["override"] = True
        return result

    def set_override(self, date: str, shift: str, name: str, username: str, open_id: str = "") -> dict:
        """设置替班覆盖"""
        if not date or not shift or not name:
            return {"success": False, "message": "缺少必要参数：date, shift, name"}
        if shift not in ("morning", "evening"):
            return {"success": False, "message": "shift 必须是 morning 或 evening"}
        
        overrides = self.schedule.setdefault("overrides", {})
        day = overrides.setdefault(date, {})
        day[shift] = {"name": name, "username": username, "open_id": open_id}
        
        # 写回文件
        try:
            with open(self.schedule_path, 'w', encoding='utf-8') as f:
                json.dump(self.schedule, f, ensure_ascii=False, indent=2)
            logger.info(f"[Schedule] 替班设置: {date} {shift} → {name}")
            return {"success": True, "message": f"已设置 {date} {'白班' if shift == 'morning' else '夜班'} 替班为 {name}"}
        except Exception as e:
            logger.error(f"[Schedule] 写入失败: {e}")
            return {"success": False, "message": f"写入失败: {e}"}
