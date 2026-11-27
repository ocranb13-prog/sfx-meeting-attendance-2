"""A tiny in-memory stand-in for the parts of Firestore this app uses (for tests only)."""
import copy
import itertools
from datetime import datetime, timezone

from firebase_admin import firestore
from google.api_core.exceptions import AlreadyExists

_ids = itertools.count(1)


def _resolve(data):
    out = {}
    for k, v in data.items():
        out[k] = datetime.now(timezone.utc) if v is firestore.SERVER_TIMESTAMP else copy.deepcopy(v)
    return out


class Snap:
    def __init__(self, ref, data):
        self.reference, self.id, self._data = ref, ref.id, data
        self.exists = data is not None

    def to_dict(self):
        return copy.deepcopy(self._data) if self._data is not None else None


class Ref:
    def __init__(self, db, coll, doc_id):
        self.db, self.coll, self.id = db, coll, doc_id

    @property
    def _store(self):
        return self.db.data.setdefault(self.coll, {})

    def get(self):
        return Snap(self, self._store.get(self.id))

    def set(self, data, merge=False):
        if merge and self.id in self._store:
            self._store[self.id].update(_resolve(data))
        else:
            self._store[self.id] = _resolve(data)

    def create(self, data):
        if self.id in self._store:
            raise AlreadyExists("exists")
        self._store[self.id] = _resolve(data)

    def update(self, data):
        row = self._store[self.id]
        for key, value in data.items():
            if isinstance(value, firestore.ArrayUnion):  # append without duplicates, like Firestore
                current = list(row.get(key, []))
                row[key] = current + [v for v in value.values if v not in current]
            else:
                row.update(_resolve({key: value}))

    def delete(self):
        self._store.pop(self.id, None)


class Query:
    def __init__(self, db, coll, filters=None, max_n=None):
        self.db, self.coll, self.filters, self.max_n = db, coll, filters or [], max_n

    def where(self, field, op, value):
        assert op == "=="
        return Query(self.db, self.coll, self.filters + [(field, value)], self.max_n)

    def limit(self, n):
        return Query(self.db, self.coll, self.filters, n)

    def select(self, _fields):
        return self

    def order_by(self, *_a, **_k):
        return self

    def count(self):
        n = len(list(self.stream()))

        class _Result:
            value = n

        class _Agg:
            def get(self_inner):
                return [[_Result()]]

        return _Agg()

    def stream(self):
        out = []
        for doc_id, data in list(self.db.data.get(self.coll, {}).items()):
            if all(data.get(f) == v for f, v in self.filters):
                out.append(Snap(Ref(self.db, self.coll, doc_id), data))
        return iter(out[: self.max_n] if self.max_n else out)


class Collection(Query):
    def document(self, doc_id=None):
        return Ref(self.db, self.coll, doc_id or f"auto{next(_ids)}")

    def add(self, data):
        ref = self.document()
        ref.set(data)
        return None, ref


class Batch:
    def __init__(self):
        self.ops = []

    def create(self, ref, data): self.ops.append(("create", ref, data))
    def set(self, ref, data): self.ops.append(("set", ref, data))
    def update(self, ref, data): self.ops.append(("update", ref, data))
    def delete(self, ref): self.ops.append(("delete", ref, None))

    def commit(self):
        for op, ref, _ in self.ops:  # atomic: check every create first
            if op == "create" and ref.id in ref._store:
                raise AlreadyExists("exists")
        for op, ref, data in self.ops:
            getattr(ref, op)(*([data] if data is not None else []))


class FakeDB:
    def __init__(self):
        self.data = {}

    def collection(self, name):
        return Collection(self, name)

    def batch(self):
        return Batch()
