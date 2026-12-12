"""Seed and verify the fixed 200-person synthetic cohort, using only the temporary probe database."""
import asyncio
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sys

import httpx
from sqlalchemy import func, select, text

from app.core.db import get_engine, get_sessionmaker
from app.core.security import hash_password
from app.models.approval import FlowInstance, FlowTemplate, FlowTemplateVersion
from app.models.attendance import DailyAttendance
from app.models.system import Department, Employee, Permission, Role, RolePermission, User, UserRole

COHORT = 200
HISTORY_COUNT = 12
ATTENDANCE_COUNT = 20
USERNAMES = tuple(f"uat02_staff_{slot:03}" for slot in range(1, COHORT + 1))
ORIGINS = {"b": "http://proxy-b"}
PERIOD = "2026-11"


async def run(mode):
    assert mode in ("seed", "matrix")
    async with get_sessionmaker()() as db, db.begin():
        if mode != "seed":
            await db.execute(text("SET TRANSACTION READ ONLY"))
        assert await db.scalar(text("SELECT current_database()")) == "uat02"
        if mode == "seed":
            assert await db.scalar(select(func.count()).select_from(User)) == 0
            department = Department(code="UAT02-PILOT", name="合成先导", status="active")
            role = Role(code="uat02_pilot", name="合成员工自助", is_super=False, data_scope_type="self", status="active")
            db.add_all([department, role])
            await db.flush()
            right = await db.scalar(select(Permission).where(Permission.code == "portal:access"))
            if right is None:
                right = Permission(code="portal:access", name="员工中心访问", module="portal")
                db.add(right)
                await db.flush()
            db.add(RolePermission(role_id=role.id, permission_id=right.id))
            users = []
            password_hash = hash_password(os.environ["UAT_SECRET_SEED"])
            for slot, username in enumerate(USERNAMES, 1):
                worker = Employee(employee_no=f"UAT02-PILOT-{slot}", name=f"合成员工{slot}", department_id=department.id,
                                  status="active", hire_date=datetime(2024, 1, 1, tzinfo=timezone.utc))
                db.add(worker)
                await db.flush()
                user = User(username=username, password_hash=password_hash,
                            employee_id=worker.id, must_change_password=False, status="active")
                db.add(user)
                await db.flush()
                users.append(user)
                db.add(UserRole(user_id=user.id, role_id=role.id))
            template = await db.scalar(select(FlowTemplate).where(FlowTemplate.business_type == "outing"))
            if template is None:
                template = FlowTemplate(business_type="outing", name="合成外出申请", status="published")
                db.add(template)
                await db.flush()
            number = (await db.scalar(select(func.max(FlowTemplateVersion.version))
                                      .where(FlowTemplateVersion.template_id == template.id)) or 0) + 1
            version = FlowTemplateVersion(template_id=template.id, version=number, published=True,
                                          published_by=users[0].id, published_at=datetime.now(timezone.utc),
                                          definition={"nodes": [{"id": "end", "name": "结束", "type": "end"}]})
            db.add(version)
            await db.flush()
            template.current_version_id = version.id
            template.status = "published"
            for slot, user in enumerate(users, 1):
                db.add_all(DailyAttendance(employee_id=user.employee_id, work_date=date(2026, 11, day),
                                           standard_minutes=480, actual_minutes=350 + slot % 31 + day)
                           for day in range(1, ATTENDANCE_COUNT + 1))
                for sequence in range(1, HISTORY_COUNT + 1):
                    day_id = f"{slot}-{sequence}"
                    db.add(FlowInstance(business_type="outing", business_id=f"uat02-history-{day_id}",
                                        idempotency_key=f"uat02-history-key-{day_id}", template_version_id=version.id,
                                        applicant_id=user.id, status="approved", current_node_key="end",
                                        form_snapshot={"title": f"合成先导申请{day_id}",
                                                       "applicant_employee_id": user.employee_id, "request_type": "outing"}))
            return

        subjects = []
        for username in USERNAMES:
            user = await db.scalar(select(User).where(User.username == username))
            requests = (await db.scalars(select(FlowInstance).where(FlowInstance.applicant_id == user.id)
                                         .order_by(FlowInstance.id.desc()))).all()
            days = (await db.scalars(select(DailyAttendance).where(DailyAttendance.employee_id == user.employee_id)
                                     .order_by(DailyAttendance.work_date))).all()
            employee = {
                "cookies": {},
                "requests": {"total": len(requests), "items": [
                    {"instance_id": row.id, "title": row.form_snapshot["title"],
                     "business_type": row.business_type, "status": row.status} for row in requests
                ]},
                "attendance": [{"work_date": row.work_date.isoformat(), "actual_minutes": row.actual_minutes}
                               for row in days],
            }
            subjects.append((username, user.employee_id, employee))
        assert len({employee_id for _, employee_id, _ in subjects}) == len(USERNAMES)
        assert all(item["requests"]["total"] == HISTORY_COUNT for _, _, item in subjects)
        assert all(len(item["attendance"]) == ATTENDANCE_COUNT for _, _, item in subjects)

    login_codes = {}
    for username, employee_id, subject in subjects:
        for key, origin in ORIGINS.items():
            async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
                response = await client.post(origin + "/api/v1/auth/login", headers={"Origin": origin},
                                             json={"username": username, "password": os.environ["UAT_SECRET_SEED"]})
                login_codes[str(response.status_code)] = login_codes.get(str(response.status_code), 0) + 1
                response.raise_for_status()
                assert response.json()["user"]["employee_id"] == employee_id
                subject["cookies"][key] = response.cookies["session_id"]
    os.umask(0o077)
    for name, entries in (("pilot", subjects[:2]), ("matrix", subjects)):
        scenario = {"period": PERIOD, "origins": ORIGINS, "subjects": [item for _, _, item in entries]}
        with Path(f"/scenario/{name}.private.json").open("x") as stream:
            json.dump(scenario, stream)
    print(json.dumps({"login_codes": login_codes, "synthetic_employees": len(subjects),
                      "expected_requests_per_employee": HISTORY_COUNT, "expected_attendance_per_employee": ATTENDANCE_COUNT}))


async def main():
    try:
        await run(sys.argv[1])
    finally:
        await get_engine().dispose()


if __name__ == "__main__":
    asyncio.run(main())
