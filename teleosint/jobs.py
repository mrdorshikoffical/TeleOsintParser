"""Фоновые задания поиска.

Один поиск = одно задание. Задание живёт в памяти процесса и отдаёт
результаты маленькими порциями: фронтенд рисует каждую новую карточку
сразу, как только она найдена.

Кандидаты проверяются пачками. Если после первого прохода подходящих
заведений меньше, чем выбрал пользователь, задание добирает кандидатов
из более широкой выборки Overpass — до выбранного количества или до
полного исчерпания города.
"""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

import site_check
import tele_parser as tp

WORKERS = 8
# Турбо-режим: в основном сеть, поэтому потоки почти не нагружают процессор.
# 128 проверок одновременно (в 16 раз больше обычного) + короткие таймауты
# и один заход по всем категориям дают ускорение больше 10×.
WORKERS_BOOST = 128
BATCH = 60
JOB_TTL = 3600
NICHES = ("site", "socials", "logo")


class Job:
    def __init__(self, params):
        self.id = "job_" + uuid.uuid4().hex[:16]
        self.params = params
        self.country = params["country"]
        self.city = params["city"]
        self.limit = params["limit"]
        self.instagram = params["instagram"]
        self.mode = params.get("mode", "search")
        self.force = bool(params.get("force"))
        self.boost = bool(params.get("boost"))
        self.exclude = set(params.get("exclude") or [])
        niches = params.get("niches") or ["site"]
        self.niches = [n for n in niches if n in NICHES] or ["site"]
        self.created = time.time()
        self.finished_at = 0

        self.lock = threading.Lock()
        self.items = []
        self.seen = set()
        self.checked_keys = set()
        self.status = "running"
        self.stage = "queued"
        self.total = 0
        self.checked = 0
        self.found = 0
        self.rejected_site = 0
        self.rejected_social = 0
        self.rejected_logo = 0
        self.rejected_dup = 0
        self.errors = 0
        self.exhausted = False
        self.warnings = []
        self.message = ""
        self.error = ""
        self.cancelled = False

    # ------------------------------------------------------------- запуск

    def start(self):
        t = threading.Thread(target=self._run, name=f"job-{self.id}", daemon=True)
        t.start()

    def cancel(self):
        self.cancelled = True
        with self.lock:
            if self.status == "running":
                self.status = "cancelled"
                self.message = "Поиск остановлен."

    def _excluded(self, item):
        if item.get("id") in self.exclude:
            return True
        return tp.dedupe_key(item) in self.exclude

    def _rejected(self, item):
        """True, если заведение не подходит под выбранные ниши."""
        site = item.get("site_check") or {}
        if "site" in self.niches and site.get("status") == "has_site":
            with self.lock:
                self.rejected_site += 1
            return True
        if "socials" in self.niches:
            social = item.get("social_check") or {}
            if social.get("has_social"):
                with self.lock:
                    self.rejected_social += 1
                return True
        if "logo" in self.niches:
            logo = item.get("logo_check") or {}
            if logo.get("has_logo"):
                with self.lock:
                    self.rejected_logo += 1
                return True
        return False

    def _inspect(self, item):
        """Полная проверка одного заведения под выбранные ниши."""
        site = site_check.check_site(item, self.country, self.force)
        item["site_check"] = site
        if "socials" in self.niches:
            item["social_check"] = site_check.check_social(item, self.country, self.force)
        if "logo" in self.niches:
            item["logo_check"] = site_check.check_logo(item, self.country, self.force)
        return item

    def _candidates(self, pool=None, parts=None):
        """Загружает кандидатов и отбрасывает уже проверенных/исключённых."""
        candidates, meta = tp.find_candidates(
            self.country, self.city, self.limit, self.instagram,
            force=False, pool=pool, parts=parts,
        )
        warnings = meta.get("failed_parts") or []
        if warnings:
            with self.lock:
                self.warnings = sorted(set(self.warnings) | set(warnings))
        fresh = []
        for c in candidates:
            if self.cancelled:
                break
            if self._excluded(c):
                continue
            dk = tp.dedupe_key(c)
            with self.lock:
                if dk in self.checked_keys:
                    continue
                self.checked_keys.add(dk)
            fresh.append(c)
        with self.lock:
            self.total += len(fresh)
        return fresh, meta

    def _check_pass(self, candidates):
        """Проверяет пачку кандидатов и сразу складывает найденное."""
        if not candidates or self.cancelled:
            return
        workers = WORKERS_BOOST if self.boost else WORKERS
        ex = ThreadPoolExecutor(max_workers=min(workers, max(1, len(candidates))))
        futs = {ex.submit(self._inspect, item): item for item in candidates}
        try:
            for fut in as_completed(futs):
                if self.cancelled:
                    break
                item = futs[fut]
                try:
                    item = fut.result()
                except Exception:  # noqa: BLE001 - одна ошибка не должна ронять поиск
                    item = None
                if item is None:
                    # Автопочинка: в турбо-режиме повторяем проверку ещё раз,
                    # прежде чем записать заведение в ошибки.
                    if self.boost and not self.cancelled:
                        try:
                            item = self._inspect(item or futs[fut])
                        except Exception:  # noqa: BLE001
                            item = None
                    if item is None:
                        with self.lock:
                            self.errors += 1
                            self.checked += 1
                        continue
                with self.lock:
                    self.checked += 1
                if self._rejected(item):
                    continue
                with self.lock:
                    dk = tp.dedupe_key(item)
                    if dk in self.seen:
                        self.rejected_dup += 1
                        continue
                    self.seen.add(dk)
                    self.items.append(item)
                    self.found = len(self.items)
                    if self.found >= self.limit:
                        break
        finally:
            for f in futs:
                f.cancel()
            ex.shutdown(wait=False, cancel_futures=True)

    def _pipeline(self):
        """Один проход поиска. В турбо-режиме может быть повторён целиком."""
        site_check.set_boost(self.boost)
        tp.set_boost(self.boost)
        try:
            self.stage = "geo"
            pool = max(300, min(tp.MAX_CANDIDATES, self.limit * 2))
            if self.boost:
                # Турбо: все категории одним заходом, без лишнего круга.
                groups = (None,)
            else:
                # Сначала самые массовые категории: первые карточки
                # появляются быстрее, а редкие добираются при нехватке.
                groups = (
                    ("amenity", "shop"),
                    ("craft", "office", "healthcare", "leisure", "tourism"),
                )
            for parts in groups:
                if self.cancelled or self.found >= self.limit:
                    break
                self.stage = "check"
                more, _ = self._candidates(pool=pool, parts=parts)
                if more and not self.cancelled:
                    self._check_pass(more)

            # Добор: расширяем выборку, пока не наберём нужное количество
            # или пока в городе не кончатся новые заведения.
            while (not self.cancelled and self.found < self.limit
                   and pool < tp.MAX_CANDIDATES):
                self.stage = "refill"
                pool = min(tp.MAX_CANDIDATES, max(pool * 2, pool + 1000))
                more, _ = self._candidates(pool=pool)
                if not more:
                    break
                self._check_pass(more)

            if self.cancelled:
                return
            self.exhausted = self.found < self.limit
            if not self.items:
                self.message = (
                    "Под выбранные ниши ничего не подошло. "
                    "Попробуйте изменить ниши или выбрать другой город."
                )
            elif self.found < self.limit:
                self.message = (
                    f"Найдено {self.found} из {self.limit}. Проверено "
                    f"{self.checked} заведений — в городе больше нет подходящих."
                )
        finally:
            site_check.set_boost(False)
            tp.set_boost(False)

    def _run(self):
        attempts = 2 if self.boost else 1
        last_err = None
        try:
            for attempt in range(attempts):
                self.error = ""
                try:
                    self._pipeline()
                    last_err = None
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = e
                    if self.cancelled:
                        break
                    if attempt + 1 < attempts:
                        # Само починка: один повтор после сетевого сбоя.
                        self.stage = "recover"
                        with self.lock:
                            self.warnings.append("Автоповтор после сбоя сети")
                        time.sleep(0.7)
            if self.cancelled:
                return
            if last_err is not None:
                self.stage = "error"
                self.error = str(last_err)
                low = self.error.lower()
                if "overpass" in low:
                    self.error = "Карты сейчас отвечают слишком медленно. Повторите поиск через минуту."
                elif "город" in low:
                    pass
                else:
                    self.error = "Не удалось загрузить данные. Проверьте интернет/VPN и повторите поиск."
            else:
                self.stage = "done"
        finally:
            with self.lock:
                if not self.cancelled and self.stage != "error":
                    self.status = "done"
                elif self.stage == "error":
                    self.status = "error"
                self.finished_at = time.time()

    # ------------------------------------------------------------- выдача

    def snapshot(self, start=0, limit=BATCH):
        limit = max(1, min(500, int(limit or BATCH)))
        with self.lock:
            chunk = self.items[start:start + limit]
            return {
                "id": self.id,
                "status": self.status,
                "stage": self.stage,
                "params": {k: v for k, v in self.params.items() if k != "exclude"},
                "total": self.total,
                "checked": self.checked,
                "found": self.found,
                "rejected_site": self.rejected_site,
                "rejected_social": self.rejected_social,
                "rejected_logo": self.rejected_logo,
                "rejected_dup": self.rejected_dup,
                "exhausted": self.exhausted,
                "errors": self.errors,
                "warnings": self.warnings,
                "message": self.message,
                "error": self.error,
                "items": chunk,
                "from": start,
                "next": start + len(chunk),
                "done": self.status in ("done", "error", "cancelled"),
            }


class JobManager:
    def __init__(self):
        self.jobs = {}
        self.lock = threading.Lock()

    def create(self, params):
        job = Job(params)
        with self.lock:
            self.jobs[job.id] = job
            self._cleanup_locked()
        job.start()
        return job

    def get(self, job_id):
        with self.lock:
            return self.jobs.get(job_id)

    def running(self):
        with self.lock:
            return any(j.status == "running" for j in self.jobs.values())

    def _cleanup_locked(self):
        now = time.time()
        dead = [
            jid for jid, j in self.jobs.items()
            if j.finished_at and now - j.finished_at > JOB_TTL
        ]
        for jid in dead:
            self.jobs.pop(jid, None)
