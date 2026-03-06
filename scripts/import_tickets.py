"""导入工单数据到向量数据库

用法: python -m feishu_bot_simple.scripts.import_tickets \
        --tickets 工单数据/元数据/ \
        --users 工单数据/负责人映射表/
"""
import csv
import os
import sys
import json
import argparse
from glob import glob


def load_user_mapping(user_dir: str) -> dict:
    """加载负责人映射表: fs_userid -> name"""
    mapping = {}
    for f in glob(os.path.join(user_dir, "*.csv")):
        with open(f, "r", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                fs_uid = row.get("fs_userid", "").strip().strip('"')
                name = row.get("name", "").strip().strip('"')
                userid = row.get("userid", "").strip().strip('"')
                if fs_uid and name:
                    mapping[fs_uid] = name
                # 有些工单的 assigneeUserid 可能是长 userid
                if userid and name:
                    mapping[userid] = name
    return mapping


def parse_tags(tags_str: str) -> str:
    """解析 tags JSON 数组为逗号分隔字符串"""
    if not tags_str or tags_str == "[]":
        return ""
    try:
        tags = json.loads(tags_str)
        if isinstance(tags, list):
            return ",".join(str(t) for t in tags)
    except:
        pass
    return ""


def load_tickets(ticket_dir: str, user_mapping: dict) -> list:
    """加载所有工单 CSV"""
    tickets = []
    seen_ids = set()
    
    for f in sorted(glob(os.path.join(ticket_dir, "*.csv"))):
        with open(f, "r", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                tid = row.get("id", "").strip().strip('"')
                if not tid or tid in seen_ids:
                    continue
                seen_ids.add(tid)
                
                subject = row.get("subject", "").strip().strip('"')
                if not subject:
                    continue
                
                # 跳过草稿
                status = row.get("status", "").strip().strip('"')
                if status == "DRAFT":
                    continue
                
                assignee_uid = row.get("assigneeUserid", "").strip().strip('"')
                assignee_name = user_mapping.get(assignee_uid, assignee_uid)
                
                tags = parse_tags(row.get("tags", ""))
                
                tickets.append({
                    "ticket_id": tid,
                    "project": row.get("project", "").strip().strip('"'),
                    "category": row.get("category", "").strip().strip('"'),
                    "subject": subject,
                    "tags": tags,
                    "assignee_userid": assignee_uid,
                    "assignee_name": assignee_name,
                    "status": status,
                    "open_date": row.get("open_date", "").strip().strip('"'),
                })
    
    return tickets


def main():
    parser = argparse.ArgumentParser(description="导入工单数据到向量数据库")
    parser.add_argument("--tickets", required=True, help="工单元数据目录")
    parser.add_argument("--users", required=True, help="负责人映射表目录")
    parser.add_argument("--memory-dir", default="./memory_data", help="向量数据库目录")
    args = parser.parse_args()
    
    print(f"加载负责人映射表: {args.users}")
    user_mapping = load_user_mapping(args.users)
    print(f"  共 {len(user_mapping)} 条映射")
    
    print(f"加载工单数据: {args.tickets}")
    tickets = load_tickets(args.tickets, user_mapping)
    print(f"  共 {len(tickets)} 条有效工单")
    
    # 统计
    projects = {}
    no_assignee = 0
    for t in tickets:
        p = t["project"]
        projects[p] = projects.get(p, 0) + 1
        if t["assignee_name"] == t["assignee_userid"]:
            no_assignee += 1
    
    print(f"\n业务线分布:")
    for p, c in sorted(projects.items(), key=lambda x: -x[1]):
        print(f"  {p}: {c}")
    
    if no_assignee:
        print(f"\n⚠️  {no_assignee} 条工单的负责人未匹配到姓名")
    
    print(f"\n导入到向量数据库: {args.memory_dir}")
    from feishu_bot_simple.memory.ticket_knowledge import ticket_knowledge
    ticket_knowledge.init(args.memory_dir)
    imported = ticket_knowledge.bulk_import(tickets)
    print(f"✅ 成功导入 {imported} 条工单")


if __name__ == "__main__":
    main()
