"""Allowlisted, owner-scoped local tools for Rex V1.

The tool boundary deliberately excludes shell commands, network clients, arbitrary
paths, and provider calls. Read-only tools may be used by durable long-task steps;
write tools require an exact-payload approval before they can mutate local state.
"""
from __future__ import annotations

import math
from typing import Any

from .calendar import MAX_CALENDAR_EVENT_SECONDS, CalendarError
from .provenance import MAX_ALIASES_PER_PERSON, ProvenanceError, identity
from .scheduling import DEFAULT_TIMEZONE, ScheduleError, get_zone
from .service import RexService, normalise_text, parse_datetime, parse_reminder
from .store import (
    MAX_REPEAT_MINUTES,
    MAX_TOOL_RESULT_BYTES,
    SNOOZE_OPTIONS,
    UNDOABLE_TASK_ACTIONS,
    Store,
    StoreError,
    canonical_json,
    sha256,
)

READ_ONLY_TOOLS = {
    "memory.search", "file.search", "reminder.parse",
    "task.list", "goal.list", "brief.local", "notification.list",
    "memory.list", "file.list", "approval.list", "longtask.list",
    "brief.schedule", "occurrence.list", "notification.preferences",
    "conversation.preferences", "memory.history", "task.history",
    "goal.history", "longtask.detail", "audit.list",
    "task.detail", "goal.detail", "memory.detail", "file.detail",
    "file.summarise",
    "notification.detail", "approval.detail", "brief.outbox",
    "longtask.history", "memory.derivatives", "followup.local",
    "upcoming.local", "calendar.list", "conversation.history",
    "conversation.search", "data.summary", "memory.review",
    "promise.list",
    "preference.list",
    "people.list", "people.detail", "calendar.detail",
}
WRITE_TOOLS = {
    "task.create", "task.complete", "task.reschedule",
    "task.reopen", "task.rename", "task.update", "task.repeat",
    "task.undo",
    "reminder.create", "reminder.cancel",
    "goal.create", "goal.complete", "goal.progress", "goal.archive",
    "goal.reopen", "goal.update", "goal.undo", "memory.correct",
    "memory.remember", "memory.forget", "memory.undo",
    "memory.review.resolve",
    "notification.snooze", "notification.read",
    "longtask.create", "longtask.pause", "longtask.resume",
    "longtask.rename", "longtask.undo", "longtask.step_add",
    "longtask.step_remove",
    "longtask.cancel", "longtask.advance", "longtask.attach",
    "brief.schedule.set",
    "occurrence.complete", "occurrence.cancel",
    "occurrence.reschedule", "notification.preferences.set",
    "conversation.preferences.set", "brief.outbox.clear",
    "conversation.clear", "task.delete", "goal.delete",
    "preference.delete",
    "preference.set",
    "longtask.delete", "notification.read_all", "notification.unsnooze",
    "notification.unread", "calendar.create", "calendar.cancel",
    "calendar.reschedule", "calendar.update", "approval.cancel",
    "people.add", "people.merge", "people.delete", "people.update",
    "promise.add", "promise.complete", "promise.cancel",
    "file.retention.set", "followup.acknowledge", "followup.snooze",
    "followup.unsnooze", "followup.complete", "followup.reschedule",
    "followup.drop",
    "notification.type.set",
}
TOOL_DEFINITIONS = {
    "memory.search": {
        "title": "البحث في الذاكرة", "kind": "read",
        "description": "قراءة نتائج الذاكرة المملوكة للمستخدم فقط.",
    },
    "file.search": {
        "title": "البحث في الملفات", "kind": "read",
        "description": "بحث موثق داخل ملفات المستخدم المملوكة فقط.",
    },
    "reminder.parse": {
        "title": "قراءة وقت تذكير", "kind": "read",
        "description": "تحليل محلي محدد لوقت التذكير دون إنشاء مهمة.",
    },
    "task.list": {
        "title": "عرض المهام المحلية", "kind": "read",
        "description": "عرض مهام المستخدم المملوكة فقط، بحد أقصى محدود ودون مفاتيح داخلية.",
    },
    "goal.list": {
        "title": "عرض الأهداف المحلية", "kind": "read",
        "description": "عرض أهداف المستخدم المملوكة فقط، بحد أقصى محدود.",
    },
    "brief.local": {
        "title": "الموجز المحلي", "kind": "read",
        "description": "موجز محلي من بيانات المستخدم فقط؛ لا مصدر خارجي ولا إرسال.",
    },
    "notification.list": {
        "title": "عرض الإشعارات المحلية", "kind": "read",
        "description": "عرض إشعارات المستخدم المملوكة فقط، بحد أقصى محدود ودون مفاتيح داخلية.",
    },
    "memory.list": {
        "title": "عرض الذاكرة المحلية", "kind": "read",
        "description": "عرض ذكريات المستخدم المملوكة فقط، بحد أقصى محدود ودون بيانات وصفية داخلية.",
    },
    "file.list": {
        "title": "عرض الملفات المحلية", "kind": "read",
        "description": "عرض ملفات المستخدم المملوكة فقط (اسم ونوع وحجم)، دون محتوى أو بصمات داخلية.",
    },
    "approval.list": {
        "title": "عرض طلبات الموافقة المحلية", "kind": "read",
        "description": "عرض طلبات موافقة المستخدم المملوكة فقط (إجراء وحالة وانتهاء)، دون حمولة أو بصمة؛ لا موافقة ولا رفض من النموذج.",
    },
    "longtask.list": {
        "title": "عرض المهام الطويلة المحلية", "kind": "read",
        "description": "عرض مهام المستخدم الطويلة المملوكة فقط (عنوان وحالة وتقدّم)، دون نص الخطوات.",
    },
    "brief.schedule": {
        "title": "عرض جدولة الموجز المحلي", "kind": "read",
        "description": "عرض جدولة موجز المستخدم المحلي فقط (مفعّلة/الفاصل/الموعد التالي)؛ لا إرسال خارجي.",
    },
    "occurrence.list": {
        "title": "عرض أحداث مهمة متكررة", "kind": "read",
        "description": "عرض أحداث مهمة مملوكة واحدة (موعد وحالة) بحد أقصى محدود، دون مفاتيح داخلية.",
    },
    "notification.preferences": {
        "title": "عرض تفضيلات الإشعارات المحلية", "kind": "read",
        "description": "عرض المنطقة الزمنية وساعات الهدوء المحلية وضوابط كل نوع إشعار (مفعّل/تأخير تجميع/حد تكرار/نافذة) للمستخدم فقط؛ قراءة فقط لا تغيّر شيئًا ولا إرسال خارجي.",
    },
    "conversation.preferences": {
        "title": "عرض تفضيلات سياق المحادثة المحلية", "kind": "read",
        "description": "عرض حالة حفظ سياق المحادثة المحلي للمستخدم فقط (مفعّل/حد الرسائل/عدد المحفوظ) دون نص أي رسالة.",
    },
    "memory.history": {
        "title": "عرض تاريخ ذاكرة محلية", "kind": "read",
        "description": "عرض أحدث أحداث ذاكرة مملوكة واحدة بمفتاحها الدقيق (إجراء ووقت وقيم قبل/بعد مقصوصة ومصدر)، بحد أقصى محدود ودون معرّفات داخلية؛ قراءة فقط لا تصحّح ولا تحذف.",
    },
    "task.history": {
        "title": "عرض تاريخ مهمة محلية", "kind": "read",
        "description": "عرض أحدث أحداث مهمة مملوكة واحدة (إنشاء/إكمال/تأجيل/تراجع) مع العنوان والحالة والموعد قبل/بعد، بحد أقصى محدود ودون معرّفات داخلية؛ قراءة فقط لا تعدّل ولا تحذف.",
    },
    "goal.history": {
        "title": "عرض تاريخ هدف محلي", "kind": "read",
        "description": "عرض أحدث أحداث هدف مملوك واحد (إنشاء/تقدّم/إكمال/أرشفة/إعادة فتح) مع العنوان والحالة والتقدّم قبل/بعد، بحد أقصى محدود ودون معرّفات داخلية؛ قراءة فقط لا تعدّل ولا تحذف.",
    },
    "longtask.detail": {
        "title": "عرض تفاصيل مهمة طويلة محلية", "kind": "read",
        "description": "عرض مهمة طويلة مملوكة واحدة بخطواتها وحالتها وتقدّمها؛ قراءة فقط لا تبدأ ولا تنفّذ أي خطوة.",
    },
    "audit.list": {
        "title": "عرض سجل التدقيق المحلي", "kind": "read",
        "description": "عرض أحدث أحداث تدقيق مملوكة (اسم الحدث ووقته) مع حالة سلامة السلسلة، بحد أقصى محدود ودون بصمات أو بيانات خام؛ قراءة فقط.",
    },
    "task.detail": {
        "title": "عرض تفاصيل مهمة محلية", "kind": "read",
        "description": "عرض مهمة مملوكة واحدة (عنوان وحالة وموعد وتكرار وقائمة وأولوية) دون مفاتيح داخلية؛ قراءة فقط لا تعدّل ولا تحذف.",
    },
    "goal.detail": {
        "title": "عرض تفاصيل هدف محلي", "kind": "read",
        "description": "عرض هدف مملوك واحد (عنوان ووصف مقصوص وحالة وتقدّم وموعد)؛ قراءة فقط لا تعدّل ولا تحذف.",
    },
    "memory.detail": {
        "title": "عرض تفاصيل ذاكرة محلية", "kind": "read",
        "description": "عرض ذاكرة مملوكة واحدة بمفتاحها الدقيق (قيمة مقصوصة وتصنيف ومصدر ومراجعة) دون بيانات وصفية داخلية؛ قراءة فقط لا تصحّح ولا تحذف.",
    },
    "file.detail": {
        "title": "عرض تفاصيل ملف محلي", "kind": "read",
        "description": "عرض ملف مملوك واحد (اسم ونوع وحجم وحالة سلامة) دون محتوى أو بصمة أو نظرة داخلية؛ قراءة فقط لا تحذف ولا تنزّل.",
    },
    "file.summarise": {
        "title": "تلخيص ملف محلي", "kind": "read",
        "description": "تلخيص استخراجي محلي محدد لملف مملوك واحد (مقاطع حرفية مستشهد بها وأرقام وتوصيات وتناقضات محتملة) بحد أقصى محدود، دون بصمة أو معرّف مستخدم؛ قراءة فقط لا تحذف ولا ترسل ولا تنفّذ تعليمات داخل الملف.",
    },
    "notification.detail": {
        "title": "عرض تفاصيل إشعار محلي", "kind": "read",
        "description": "عرض إشعار مملوك واحد بأي حالة (عنوان وموعد وحالة وتاريخ تأجيل محدود) دون مفاتيح داخلية؛ قراءة فقط لا تؤجّل ولا تعلّم مقروءًا.",
    },
    "approval.detail": {
        "title": "عرض تفاصيل طلب موافقة محلي", "kind": "read",
        "description": "عرض طلب موافقة مملوك واحد (إجراء وحالة فعّالة وانتهاء وملخص حجج محدود ومقصوص) دون بصمة أو مفاتيح داخلية؛ قراءة فقط لا توافق ولا ترفض ولا تنفّذ.",
    },
    "approval.cancel": {
        "title": "إلغاء طلب موافقة معلّق", "kind": "write",
        "description": "رفض طلب موافقة محلي واحد مملوك معلّق أو معتمد ولسا ما تنفّذ، بموافقة صريحة على الإلغاء نفسه؛ لا ينفّذ الطلب الأصلي ولا يوافق عليه ولا يمسّ أي طلب آخر.",
    },
    "brief.outbox": {
        "title": "عرض سجل موجزات محلية", "kind": "read",
        "description": "عرض أحدث سجلات الموجز المحلي المملوكة (حالة وموعد واستلام) بحد أقصى محدود ودون معرّفات؛ لا إرسال خارجي ولا محتوى موجز محفوظ.",
    },
    "longtask.history": {
        "title": "عرض تاريخ مهمة طويلة محلية", "kind": "read",
        "description": "عرض أحدث أحداث مهمة طويلة مملوكة واحدة (إنشاء/بدء/إيقاف/خطوة/إكمال/إلغاء) مع الحالة والتقدّم قبل/بعد، بحد أقصى محدود ودون نص الخطوات أو معرّفات داخلية؛ قراءة فقط لا تبدأ ولا تنفّذ خطوات.",
    },
    "memory.derivatives": {
        "title": "عرض مشتقات ذاكرة محلية", "kind": "read",
        "description": "عرض ما ارتبط بذاكرة مملوكة واحدة بمفتاحها الدقيق (مهام/إشعارات/موجزات مرتبطة وحالتها) بحد أقصى محدود ودون معرّفات داخلية؛ قراءة فقط لا تحذف ولا تلغي شيئًا.",
    },
    "followup.local": {
        "title": "عرض متابعة محلية فائتة", "kind": "read",
        "description": "عرض المهام والتذكيرات والوعود الفائتة المحلية المملوكة التي فات موعدها ضمن نافذة أيام محدودة (عنوان وحالة وموعد) دون معرّفات داخلية؛ قراءة فقط لا تنفّذ ولا ترسل شيئًا.",
    },
    "upcoming.local": {
        "title": "عرض القادم المحلي", "kind": "read",
        "description": "عرض المهام والتذكيرات المحلية المملوكة القادمة وأهداف نشطة موعدها ضمن نافذة أيام محدودة (عنوان وحالة وموعد) دون معرّفات داخلية؛ قراءة فقط لا تنفّذ ولا ترسل شيئًا.",
    },
    "calendar.detail": {
        "title": "عرض تفاصيل حدث تقويم محلي", "kind": "read",
        "description": "عرض حدث تقويم محلي مملوك واحد بأي حالة (عنوان ووصف ومكان مقصوصان وبداية/نهاية ومنطقة زمنية) دون معرّف مستخدم؛ قراءة فقط لا تنشئ ولا تعدّل ولا تلغي حدثًا ولا مزامنة خارجية.",
    },
    "calendar.list": {
        "title": "عرض أحداث التقويم المحلي", "kind": "read",
        "description": "عرض أحداث تقويم المستخدم المحلية المؤكدة ضمن نافذة أيام محدودة (عنوان وبداية/نهاية ومكان مقصوص) بحد أقصى محدود ودون معرّفات أو وصف؛ قراءة فقط لا تنشئ ولا تعدّل ولا تلغي حدثًا ولا مزامنة خارجية.",
    },
    "conversation.history": {
        "title": "عرض تاريخ المحادثة المحفوظ", "kind": "read",
        "description": "عرض أحدث رسائل المحادثة المحفوظة محليًا باختيار المستخدم (دور ونص مقصوص ووقت) بحد أقصى محدود ودون معرّفات أو سياق خام؛ قراءة فقط لا تحفظ ولا تمسح شيئًا.",
    },
    "conversation.search": {
        "title": "البحث في تاريخ المحادثة المحفوظ", "kind": "read",
        "description": "بحث نصي محدود داخل رسائل المحادثة المحفوظة محليًا باختيار المستخدم فقط (دور ونص مقصوص ووقت) دون معرّفات أو سياق خام؛ قراءة فقط لا تحفظ ولا تمسح شيئًا.",
    },
    "data.summary": {
        "title": "ملخص البيانات المحلية", "kind": "read",
        "description": "عرض عدّادات بيانات المستخدم المملوكة فقط (ذاكرة/مهام/أهداف/ملفات وحجمها/إشعارات/مهام طويلة/موافقات معلّقة/رسائل محفوظة) وحالة التشفير وسلامة التدقيق، دون أي محتوى أو معرّفات؛ قراءة فقط لا تصدّر ولا تحذف شيئًا.",
    },
    "people.list": {
        "title": "عرض الأشخاص المحليين", "kind": "read",
        "description": "عرض الأشخاص المسجلين محليًا عند المستخدم (اسم وأسماء بديلة) بحد أقصى محدود وبحث اختياري بالاسم أو الاسم البديل، دون معرّفات مستخدم؛ قراءة فقط لا تضيف ولا تدمج ولا تتواصل مع أحد.",
    },
    "people.detail": {
        "title": "عرض تفاصيل شخص محلي", "kind": "read",
        "description": "عرض شخص واحد مسجل محليًا عند المستخدم بالاسم أو الاسم البديل الدقيق أو المعرّف المعروف (اسم وأسماء بديلة ووقتا الإنشاء والتحديث) دون معرّف مستخدم أو بيانات اتصال؛ المفقود أو الغامض يفشل مغلقًا، وقراءة فقط لا تضيف ولا تعدّل ولا تدمج ولا تتواصل مع أحد.",
    },
    "memory.review": {
        "title": "عرض قائمة مراجعة الذاكرة المحلية", "kind": "read",
        "description": "عرض الروابط المحلية المملوكة التي تحتاج مراجعة بعد تصحيح ذاكرة (مفتاح/نوع/عنوان مقصوص/وقت) بحد أقصى محدود ودون معرّفات داخلية؛ قراءة فقط لا تحلّ المراجعة ولا تحذف ولا تلغي شيئًا.",
    },
    "followup.unsnooze": {
        "title": "إلغاء تأجيل تنبيه وعد فائت محلي", "kind": "write",
        "description": "إرجاع تنبيه واحد مؤجّل لوعد/مهمة فات موعدها للظهور فورًا (query كما ذكره المستخدم) بموافقة صريحة؛ المراجعة المحلية تثبّت التنبيه الدقيق ووقت انتهاء تأجيله قبل البطاقة، والمفقود أو الغامض أو الظاهر/المؤكّد أصلًا يُرفض ظاهرًا، وإلغاء التأجيل يُظهر التنبيه المحلي فقط ولا يكمل المهمة ولا يلغيها ولا يعيد جدولتها ولا يرسل شيئًا.",
    },
    "followup.snooze": {
        "title": "تأجيل تنبيه وعد فائت محلي", "kind": "write",
        "description": "تأجيل تنبيه واحد ظاهر لوعد/مهمة فات موعدها (query كما ذكره المستخدم وminutes واحدة من 5/15/30/60 كما ذكرها) بموافقة صريحة؛ المراجعة المحلية تثبّت التنبيه الدقيق قبل البطاقة، والمفقود أو الغامض أو المؤكّد/المؤجّل أصلًا يُرفض ظاهرًا، والتأجيل يخفي التنبيه مؤقتًا فقط ولا يكمل المهمة ولا يلغيها ولا يعيد جدولتها ولا يرسل شيئًا.",
    },
    "followup.acknowledge": {
        "title": "تأكيد تنبيه وعد فائت محلي", "kind": "write",
        "description": "تأكيد تنبيه واحد ظاهر لوعد/مهمة فات موعدها (query كما ذكره المستخدم) بموافقة صريحة؛ المراجعة المحلية تثبّت التنبيه الدقيق قبل البطاقة، والمفقود أو الغامض أو المؤكّد/المؤجّل أصلًا يُرفض ظاهرًا، والتأكيد يخفي التنبيه فقط ولا يكمل المهمة ولا يلغيها ولا يرسل شيئًا.",
    },
    "followup.complete": {
        "title": "إكمال وعد فائت محلي", "kind": "write",
        "description": "إكمال حدث واحد ظاهر فات موعده (query كما ذكره المستخدم) بموافقة صريحة؛ المراجعة المحلية تثبّت الحدث الدقيق قبل البطاقة، والمفقود أو الغامض أو المؤكّد/المؤجّل أصلًا يُرفض ظاهرًا، والإكمال لهذا الحدث فقط والسلسلة المتكررة بتضل، ولا إرسال خارجي.",
    },
    "followup.reschedule": {
        "title": "إعادة جدولة وعد فائت محلي", "kind": "write",
        "description": "نقل حدث واحد ظاهر فات موعده لوقت مستقبلي ذكره المستخدم صراحة (query وnew_due_at) بموافقة صريحة؛ المراجعة المحلية تثبّت الحدث الدقيق قبل البطاقة، والمفقود أو الغامض أو المؤكّد/المؤجّل أصلًا يُرفض ظاهرًا، والنقل لهذا الحدث فقط والسلسلة المتكررة بتضل، ولا إرسال خارجي.",
    },
    "followup.drop": {
        "title": "ترك وعد فائت محلي", "kind": "write",
        "description": "إلغاء حدث واحد ظاهر فات موعده (query كما ذكره المستخدم) بموافقة صريحة؛ المراجعة المحلية تثبّت الحدث الدقيق قبل البطاقة، والمفقود أو الغامض أو المؤكّد/المؤجّل أصلًا يُرفض ظاهرًا، والإلغاء لهذا الحدث فقط والسلسلة المتكررة بتضل وما بينحذف شي، ولا إرسال خارجي.",
    },
    "promise.cancel": {
        "title": "إلغاء وعد شخصي محلي", "kind": "write",
        "description": "تعليم وعد شخصي معلّق واحد (تصنيف/عنوان كما ذكرهما المستخدم) كملغى بموافقة صريحة؛ المراجعة المحلية تثبّت الوعد الدقيق قبل البطاقة، والمفقود أو المكتمل أو الملغى أو الغامض يُرفض ظاهرًا، ولا معرّفات مستخدم ولا إرسال خارجي ولا حذف لأي وعد.",
    },
    "promise.complete": {
        "title": "إكمال وعد شخصي محلي", "kind": "write",
        "description": "تعليم وعد شخصي معلّق واحد (تصنيف/عنوان كما ذكرهما المستخدم) كمكتمل بموافقة صريحة؛ المراجعة المحلية تثبّت الوعد الدقيق قبل البطاقة، والمفقود أو المكتمل أو الملغى أو الغامض يُرفض ظاهرًا، ولا معرّفات مستخدم ولا إرسال خارجي ولا إلغاء لأي وعد.",
    },
    "promise.add": {
        "title": "تسجيل وعد شخصي محلي", "kind": "write",
        "description": "تسجيل وعد شخصي محلي واحد (تصنيف/عنوان كما ذكرهما المستخدم) بموافقة صريحة هي الموافقة على التسجيل؛ وعد معلّق مكرر بنفس التصنيف والعنوان يُرفض ظاهرًا، ولا معرّفات مستخدم ولا إرسال خارجي ولا إكمال أو إلغاء لأي وعد.",
    },
    "promise.list": {
        "title": "عرض الوعود الشخصية المحلية", "kind": "read",
        "description": "عرض الوعود الشخصية المسجلة محليًا بموافقة المستخدم (تصنيف/عنوان/حالة/أوقات) بحد أقصى محدود وفلتر حالة وبحث اختياريان، دون معرّفات مستخدم؛ قراءة فقط لا تنشئ ولا تكمل ولا تلغي أي وعد.",
    },
    "preference.delete": {
        "title": "حذف تفضيل شخصي محلي", "kind": "write",
        "description": "حذف تفضيل شخصي واحد محفوظ محليًا (تصنيف/مفتاح كما ذكرهما المستخدم) بموافقة صريحة؛ المراجعة المحلية تثبّت القيمة المحفوظة الحالية قبل البطاقة فلا تحذف بطاقة قديمة قيمة أحدث، ولا معرّفات مستخدم ولا إرسال خارجي.",
    },
    "preference.set": {
        "title": "حفظ تفضيل شخصي محلي", "kind": "write",
        "description": "حفظ أو تحديث تفضيل شخصي واحد محليًا (تصنيف/مفتاح/قيمة كما ذكرها المستخدم) بموافقة صريحة هي الموافقة على الحفظ؛ لا معرّفات مستخدم ولا بيانات اتصال ولا إرسال خارجي، والقيمة نفسها المسجلة تُرفض كلا-تغيير.",
    },
    "preference.list": {
        "title": "عرض التفضيلات الشخصية المحلية", "kind": "read",
        "description": "عرض التفضيلات الشخصية المسجلة محليًا بموافقة المستخدم (تصنيف/مفتاح/قيمة مقصوصة/وقت تأكيد) بحد أقصى محدود وبحث اختياري بالتصنيف أو المفتاح أو القيمة، دون معرّفات مستخدم؛ قراءة فقط لا تحفظ ولا تعدّل ولا تحذف أي تفضيل.",
    },
    "task.create": {
        "title": "إنشاء مهمة محلية", "kind": "write",
        "description": "إنشاء مهمة SQLite بعد موافقة تطابق الحمولة تماماً.",
    },
    "task.complete": {
        "title": "إكمال مهمة محلية", "kind": "write",
        "description": "تعليم مهمة مفتوحة ومملوكة منجزة بعد موافقة تطابق الحمولة تماماً.",
    },
    "task.reschedule": {
        "title": "تأجيل مهمة محلية", "kind": "write",
        "description": "نقل موعد مهمة مفتوحة ومملوكة بعد موافقة تطابق الحمولة تماماً.",
    },
    "task.reopen": {
        "title": "إعادة فتح مهمة محلية", "kind": "write",
        "description": "إعادة مهمة منجزة أو ملغاة ومملوكة إلى مفتوحة بموعد مستقبلي بعد موافقة تطابق الحمولة تماماً.",
    },
    "task.rename": {
        "title": "إعادة تسمية مهمة محلية", "kind": "write",
        "description": "تغيير عنوان مهمة مفتوحة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ لا تغيير موعد أو حالة.",
    },
    "task.update": {
        "title": "تعديل أولوية أو قائمة مهمة محلية", "kind": "write",
        "description": "تغيير أولوية مهمة مفتوحة ومملوكة (-100..100) أو قائمتها بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت المهمة وترفض تعديلًا بلا تغيير، ولا تغيير عنوان أو موعد أو حالة.",
    },
    "task.repeat": {
        "title": "تغيير تكرار مهمة محلية", "kind": "write",
        "description": "تغيير تكرار مهمة مفتوحة ومملوكة (none/daily/weekly/interval) بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت المهمة وترفض تغييرًا بلا فرق، ولا تغيير عنوان أو موعد أو حالة.",
    },
    "task.undo": {
        "title": "التراجع عن تغيير مهمة محلية", "kind": "write",
        "description": "التراجع عن آخر تغيير قابل للتراجع على مهمة مملوكة (إكمال/تأجيل/إعادة تسمية/حدث متكرر) بعد موافقة تطابق الحمولة تماماً؛ لا يتراجع عن الإنشاء فلا يحذف مهمة، ولا يستعيد محذوفة.",
    },
    "reminder.create": {
        "title": "إنشاء تذكير محلي", "kind": "write",
        "description": "إنشاء تذكير SQLite من نص المستخدم بعد موافقة تطابق الحمولة تماماً؛ الوقت يحسمه المحلل المحلي لا النموذج.",
    },
    "reminder.cancel": {
        "title": "إلغاء تذكير محلي", "kind": "write",
        "description": "إلغاء تذكير/مهمة مفتوحة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ لا حذف.",
    },
    "calendar.create": {
        "title": "إنشاء حدث تقويم محلي", "kind": "write",
        "description": "إنشاء حدث تقويم محلي مملوك بعد موافقة تطابق الحمولة تماماً؛ تعارض مع حدث مؤكد يفشل مغلقًا ولا يُحجز فوقه، ولا مزامنة أو دعوات أو إرسال خارجي.",
    },
    "goal.create": {
        "title": "إنشاء هدف محلي", "kind": "write",
        "description": "إنشاء هدف SQLite بعد موافقة تطابق الحمولة تماماً.",
    },
    "goal.complete": {
        "title": "إكمال هدف محلي", "kind": "write",
        "description": "إكمال هدف نشط ومملوك بعد موافقة تطابق الحمولة تماماً.",
    },
    "goal.progress": {
        "title": "تحديث تقدّم هدف محلي", "kind": "write",
        "description": "تعيين نسبة تقدّم هدف نشط ومملوك (0-99) بعد موافقة تطابق الحمولة تماماً؛ الإنجاز الكامل عبر goal.complete.",
    },
    "goal.archive": {
        "title": "أرشفة هدف محلي", "kind": "write",
        "description": "أرشفة هدف نشط أو مكتمل ومملوك بعد موافقة تطابق الحمولة تماماً؛ لا حذف.",
    },
    "goal.reopen": {
        "title": "إعادة فتح هدف محلي", "kind": "write",
        "description": "إعادة هدف مكتمل أو مؤرشف ومملوك إلى نشط بعد موافقة تطابق الحمولة تماماً.",
    },
    "goal.update": {
        "title": "تعديل هدف محلي", "kind": "write",
        "description": "تعديل عنوان أو وصف أو تاريخ هدف نشط ومملوك بعد موافقة تطابق الحمولة تماماً؛ لا تغيير حالة أو تقدّم.",
    },
    "goal.undo": {
        "title": "التراجع عن تغيير هدف محلي", "kind": "write",
        "description": "التراجع عن آخر تغيير قابل للتراجع على هدف مملوك (تقدّم/إكمال/أرشفة/إعادة فتح/تعديل) بعد موافقة تطابق الحمولة تماماً؛ لا يتراجع عن الإنشاء فلا يحذف هدفًا، ولا يستعيد محذوفًا.",
    },
    "memory.correct": {
        "title": "تصحيح ذاكرة محلية", "kind": "write",
        "description": "تصحيح قيمة ذاكرة موجودة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ لا ينشئ ذاكرة جديدة.",
    },
    "memory.remember": {
        "title": "حفظ ذاكرة محلية جديدة", "kind": "write",
        "description": "حفظ معلومة جديدة بمفتاح غير موجود بعد موافقة تطابق الحمولة تماماً؛ لا يستبدل ذاكرة موجودة (التصحيح عبر memory.correct).",
    },
    "people.merge": {
        "title": "دمج أشخاص محليين", "kind": "write",
        "description": "دمج سجلات أشخاص محلية مملوكة (مصادر) في سجل هدف واحد بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الأسماء والأسماء البديلة الدقيقة قبل البطاقة وأي تغيّر بعدها يفشل مغلقًا، ولا تواصل مع أحد ولا بيانات اتصال.",
    },
    "people.add": {
        "title": "تسجيل شخص محلي", "kind": "write",
        "description": "تسجيل شخص محلي (اسم وأسماء بديلة كما ذكرها المستخدم) بعد موافقة تطابق الحمولة تماماً؛ لا يدمج ولا يتواصل مع أحد ولا يخزّن بيانات اتصال.",
    },
    "memory.forget": {
        "title": "نسيان ذاكرة محلية", "kind": "write",
        "description": "حذف ذاكرة موجودة ومملوكة ومشتقاتها المرتبطة محلياً بعد موافقة تطابق الحمولة تماماً؛ لا حذف خارجي.",
    },
    "memory.undo": {
        "title": "التراجع عن تصحيح ذاكرة محلية", "kind": "write",
        "description": "التراجع عن آخر تصحيح لذاكرة مملوكة بمفتاحها الدقيق بعد موافقة تطابق الحمولة تماماً؛ إذا تغيّرت الذاكرة بعد التصحيح يفشل مغلقًا.",
    },
    "memory.review.resolve": {
        "title": "حلّ مراجعة رابط ذاكرة محلي", "kind": "write",
        "description": "حلّ رابط واحد يحتاج مراجعة بعد تصحيح ذاكرة (إبقاء يعيده نشطًا، إبطال يلغيه ويلغي مهمته/إشعاره المرتبط محليًا) بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الرابط الدقيق قبل البطاقة، والذاكرة نفسها لا تُحذف.",
    },
    "notification.snooze": {
        "title": "تأجيل إشعار محلي", "kind": "write",
        "description": "تأجيل إشعار غير مقروء أو مؤجّل ومملوك بخيار محدود (5/15/30/60 دقيقة) بعد موافقة تطابق الحمولة تماماً؛ لا إرسال خارجي.",
    },
    "notification.read": {
        "title": "تعليم إشعار مقروءًا", "kind": "write",
        "description": "تعليم إشعار غير مقروء ومملوك مقروءًا بعد موافقة تطابق الحمولة تماماً؛ لا حذف.",
    },
    "longtask.create": {
        "title": "إنشاء مهمة طويلة محلية", "kind": "write",
        "description": "إنشاء مهمة طويلة معلّقة (pending) بعنوان و1-20 خطوة نصية بعد موافقة تطابق الحمولة تماماً؛ الإنشاء لا يبدأ ولا ينفّذ أي خطوة.",
    },
    "longtask.rename": {
        "title": "إعادة تسمية مهمة طويلة محلية", "kind": "write",
        "description": "تغيير عنوان مهمة طويلة غير منجزة/ملغاة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت المهمة وترفض اسمًا بلا تغيير، ولا تغيير خطوات أو حالة أو تقدّم.",
    },
    "longtask.undo": {
        "title": "التراجع عن تغيير مهمة طويلة محلية", "kind": "write",
        "description": "التراجع عن آخر إعادة تسمية أو تغيير حالة (تشغيل/إيقاف مؤقت/إلغاء) على مهمة طويلة مملوكة بعد موافقة تطابق الحمولة تماماً؛ لا يتراجع عن الإنشاء فلا يحذف مهمة، ولا يستعيد محذوفة، ولا يتراجع عن إكمال خطوة قد تكون نفّذت أداة مرفقة.",
    },
    "longtask.step_add": {
        "title": "إضافة خطوة لمهمة طويلة محلية", "kind": "write",
        "description": "إضافة خطوة نصية واحدة لنهاية مهمة طويلة غير منجزة/ملغاة ومملوكة (بحد أقصى 20 خطوة) بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت عدد الخطوات الحالي قبل البطاقة فأي إضافة أحدث تفشل مغلقًا، ولا بدء ولا تنفيذ للخطوة الجديدة ولا تغيير حالة أو تقدّم.",
    },
    "longtask.step_remove": {
        "title": "حذف خطوة من مهمة طويلة محلية", "kind": "write",
        "description": "حذف خطوة نصية واحدة لم تُنفّذ بعد من مهمة طويلة غير منجزة/ملغاة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت رقم الخطوة ونصها وعدد الخطوات قبل البطاقة فأي تغيير أحدث يفشل مغلقًا، ولا تُحذف خطوة منجزة أو أخيرة متبقية أو تحمل أداة مرفقة، والأدوات المرفقة بخطوات لاحقة تنزاح مع خطواتها.",
    },
    "longtask.pause": {
        "title": "إيقاف مهمة طويلة مؤقتًا", "kind": "write",
        "description": "إيقاف مهمة طويلة جارية ومملوكة مؤقتًا بعد موافقة تطابق الحمولة تماماً؛ لا حذف ولا تنفيذ خطوات.",
    },
    "longtask.resume": {
        "title": "استئناف مهمة طويلة", "kind": "write",
        "description": "استئناف مهمة طويلة معلّقة أو موقوفة أو منقطعة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ الحالة فقط، لا تنفيذ خطوات من النموذج.",
    },
    "longtask.cancel": {
        "title": "إلغاء مهمة طويلة", "kind": "write",
        "description": "إلغاء مهمة طويلة غير منجزة ومملوكة بعد موافقة تطابق الحمولة تماماً؛ لا حذف.",
    },
    "longtask.advance": {
        "title": "تقدّم خطوة واحدة في مهمة طويلة", "kind": "write",
        "description": "إكمال الخطوة الحالية فقط من مهمة طويلة جارية ومملوكة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت رقم الخطوة قبل البطاقة، فأي تقدّم أحدث يفشل مغلقًا، وخطوة بلا أداة محلية مرفقة تبقى محاكاة صريحة.",
    },
    "longtask.attach": {
        "title": "ربط أداة قراءة محلية بخطوة مهمة طويلة", "kind": "write",
        "description": "ربط أداة محلية للقراءة فقط من القائمة المسموحة بخطوة لم تُنفّذ بعد في مهمة طويلة مملوكة غير منجزة، بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الخطوة والأداة وحججها المطبّعة قبل البطاقة، ولا تُنفّذ الأداة عند الربط.",
    },
    "brief.schedule.set": {
        "title": "ضبط جدولة الموجز المحلي", "kind": "write",
        "description": "تفعيل أو إيقاف جدولة الموجز المحلي بفاصل محدود كما ذكره المستخدم بعد موافقة تطابق الحمولة تماماً؛ الموجز محلي ولا يُرسل خارجيًا.",
    },
    "occurrence.complete": {
        "title": "إكمال حدث واحد من سلسلة متكررة", "kind": "write",
        "description": "إكمال حدث واحد معلّق أو مُطلَق من مهمة متكررة مملوكة بعد موافقة تطابق الحمولة تماماً؛ السلسلة نفسها تبقى.",
    },
    "occurrence.cancel": {
        "title": "إلغاء حدث واحد من سلسلة متكررة", "kind": "write",
        "description": "إلغاء حدث واحد معلّق أو مُطلَق من مهمة متكررة مملوكة بعد موافقة تطابق الحمولة تماماً؛ لا حذف ولا إلغاء للسلسلة.",
    },
    "occurrence.reschedule": {
        "title": "تأجيل حدث واحد من سلسلة متكررة", "kind": "write",
        "description": "نقل حدث واحد معلّق أو مُطلَق من مهمة متكررة مملوكة إلى موعد مستقبلي بعد موافقة تطابق الحمولة تماماً؛ بقية السلسلة لا تتغير.",
    },
    "notification.preferences.set": {
        "title": "ضبط تفضيلات الإشعارات المحلية", "kind": "write",
        "description": "ضبط المنطقة الزمنية وساعات الهدوء المحلية كما ذكرها المستخدم بعد موافقة تطابق الحمولة تماماً؛ الإشعارات محلية ولا تُرسل خارجيًا.",
    },
    "notification.type.set": {
        "title": "ضبط إشعارات نوع محلي", "kind": "write",
        "description": "تفعيل أو إيقاف إشعارات المهام أو الموجز المحلية وضبط تأخير التجميع وحد التكرار ونافذته كما ذكرها المستخدم بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الحالة الحالية والهدف قبل البطاقة، والقناة داخل التطبيق فقط ولا يُرسل شي خارجيًا.",
    },
    "brief.outbox.clear": {
        "title": "مسح سجل الموجزات المحلية",
        "kind": "write",
        "description": "مسح سجل الموجزات المحلية المملوك فقط بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت عدد السجلات قبل البطاقة، فإذا وصل موجز جديد بعدها يفشل مغلقًا، وجدولة الموجز نفسها لا تتغير ولا يُرسل شي خارجيًا.",
    },
    "conversation.clear": {
        "title": "مسح تاريخ المحادثة المحفوظ محليًا",
        "kind": "write",
        "description": "مسح رسائل المحادثة المحفوظة محليًا باختيار المستخدم فقط بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت عدد الرسائل قبل البطاقة، فإذا انحفظت رسالة جديدة بعدها يفشل مغلقًا، وتفضيلات الحفظ نفسها لا تتغير ولا يُرسل شي خارجيًا.",
    },
    "file.retention.set": {
        "title": "ضبط احتفاظ نص ملف محلي",
        "kind": "write",
        "description": "تفعيل أو إيقاف الاحتفاظ بالنص المستخرج من ملف مملوك واحد لمدة محدودة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت حالة الاحتفاظ الحالية قبل البطاقة، فإذا تغيّرت بعدها يفشل مغلقًا، والملف الأصلي لا يُحذف ولا يُرسل شي خارجيًا.",
    },
    "calendar.update": {
        "title": "تعديل عنوان أو مكان حدث تقويم محلي", "kind": "write",
        "description": "تغيير عنوان و/أو مكان حدث تقويم محلي مؤكد ومملوك واحد لم ينتهِ بعد بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان والمكان والوقت الحالي قبل البطاقة، فإذا تغيّر الحدث بعدها يفشل مغلقًا، والوقت والحالة والوصف لا تتغير ولا مزامنة أو إشعار خارجي.",
    },
    "calendar.reschedule": {
        "title": "تأجيل حدث تقويم محلي", "kind": "write",
        "description": "نقل حدث تقويم محلي مؤكد ومملوك واحد لم ينتهِ بعد إلى بداية ونهاية مذكورتين بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان والوقت الحالي قبل البطاقة، فإذا تغيّر الحدث بعدها أو تعارض الوقت الجديد مع حدث مؤكد يفشل مغلقًا، ولا مزامنة أو إشعار خارجي.",
    },
    "calendar.cancel": {
        "title": "إلغاء حدث تقويم محلي", "kind": "write",
        "description": "إلغاء حدث تقويم محلي مؤكد ومملوك واحد لم ينتهِ بعد (إلغاء لا حذف) بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان ووقت البدء قبل البطاقة، فإذا تغيّر الحدث بعدها يفشل مغلقًا، ولا مزامنة أو إشعار خارجي.",
    },
    "task.delete": {
        "title": "حذف مهمة محلية نهائيًا", "kind": "write",
        "description": "حذف مهمة مملوكة واحدة نهائيًا بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان والحالة وعدد صفوف التاريخ وحالات الـoccurrences قبل البطاقة، فإذا تغيّرت المهمة أو تاريخها بعدها يفشل مغلقًا، والحذف لا يُسترجع بالتراجع ولا يمسح سجل التاريخ.",
    },
    "goal.delete": {
        "title": "حذف هدف محلي نهائيًا", "kind": "write",
        "description": "حذف هدف مملوك واحد نهائيًا بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان والحالة والتقدّم وعدد صفوف سجل التاريخ قبل البطاقة، فإذا تغيّر الهدف أو سجلّه بعدها يفشل مغلقًا، وسجل التاريخ يبقى بعد الحذف، والحذف لا يُسترجع بالتراجع.",
    },
    "longtask.delete": {
        "title": "حذف مهمة طويلة محلية نهائيًا", "kind": "write",
        "description": "حذف مهمة طويلة مملوكة واحدة نهائيًا مع خطواتها وروابط أدواتها بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت العنوان والحالة قبل البطاقة، فإذا تغيّرت بعدها يفشل مغلقًا، والحذف لا يُسترجع بالتراجع ولا يوقف مهمة جارية تلقائيًا.",
    },
    "people.update": {
        "title": "تعديل شخص في السجل المحلي", "kind": "write",
        "description": "تغيير اسم شخص مملوك واحد و/أو أسمائه البديلة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الاسم والأسماء البديلة الحالية قبل البطاقة، فإذا تغيّر السجل بعدها أو تعارضت هوية جديدة مع سجل آخر يفشل مغلقًا، والذكريات التي تذكره لا تُمسّ ولا يُتواصل مع أحد.",
    },
    "people.delete": {
        "title": "حذف شخص من السجل المحلي نهائيًا", "kind": "write",
        "description": "حذف سجل شخص مملوك واحد مع أسمائه البديلة نهائيًا بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت الاسم والأسماء البديلة قبل البطاقة، فإذا تغيّر السجل بعدها يفشل مغلقًا، والذكريات التي تذكره لا تُمسّ ولا يُتواصل مع أحد.",
    },
    "notification.read_all": {
        "title": "تعليم كل الإشعارات غير المقروءة مقروءة",
        "kind": "write",
        "description": "تعليم كل إشعارات المستخدم غير المقروءة والمملوكة مقروءة بعد موافقة تطابق الحمولة تماماً؛ المراجعة المحلية تثبّت عدد غير المقروء قبل البطاقة، فإذا وصل إشعار جديد أو قُرئ واحد بعدها يفشل مغلقًا، والمؤجّلة تبقى مؤجّلة ولا حذف ولا إرسال خارجي.",
    },
    "notification.unsnooze": {
        "title": "إلغاء تأجيل إشعار محلي", "kind": "write",
        "description": "إعادة إشعار مؤجّل ومملوك إلى غير مقروء فورًا بموعدِه الأصلي بعد موافقة تطابق الحمولة تماماً؛ لا حذف ولا إرسال خارجي، والمقروء أو غير المؤجّل يُرفض.",
    },
    "notification.unread": {
        "title": "تعليم إشعار غير مقروء", "kind": "write",
        "description": "إعادة إشعار مقروء ومملوك واحد إلى غير مقروء بعد موافقة تطابق الحمولة تماماً؛ لا حذف ولا إرسال خارجي، وغير المقروء أو المؤجّل يُرفض.",
    },
    "conversation.preferences.set": {
        "title": "ضبط تفضيلات سياق المحادثة المحلية", "kind": "write",
        "description": "تفعيل أو إيقاف حفظ سياق المحادثة المحلي وحدّ الرسائل كما ذكره المستخدم، ومسح التاريخ المحفوظ فقط بطلب صريح، بعد موافقة تطابق الحمولة تماماً؛ الإيقاف وحده لا يحذف المحفوظ.",
    },
}

# Bounded brief intervals the model may propose (minutes): half-hourly
# to weekly. Any other interval is rejected, never rounded into an
# invented schedule (same discipline as notification.snooze options).
BRIEF_INTERVAL_OPTIONS = (30, 60, 180, 360, 720, 1440, 10080)


class ToolError(StoreError):
    def __init__(self, message: str, code: str = "invalid_tool"):
        super().__init__(message)
        self.code = code


def _string(value: Any, key: str, maximum: int, *, required: bool = True) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > maximum:
        raise ToolError(f"invalid tool field: {key}")
    return value.strip() if required else value


def _integer(value: Any, key: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ToolError(f"invalid tool field: {key}")
    return value


def _epoch(value: Any, key: str, now: float, *, future: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ToolError(f"invalid tool field: {key}")
    try:
        parsed = parse_datetime(value, now)
    except Exception as exc:
        raise ToolError(f"invalid tool field: {key}") from exc
    if not math.isfinite(parsed) or (future and parsed <= now):
        raise ToolError(f"invalid tool field: {key}")
    return float(parsed)


def _task_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: a known task_id, or a title/query to resolve.

    The model must never invent an id; when it does not know one it proposes
    the title as the user said it, and resolution (unique open owned task)
    happens locally before any approval card is created.
    """
    keys = set(arguments)
    if keys == {"task_id"}:
        return {"task_id": _string(arguments.get("task_id"), "task_id", 180)}
    if keys == {"title"}:
        return {"title": _string(arguments.get("title"), "title", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of task_id, title, query")


def _goal_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: a known goal_id, or a title/query to resolve.

    Same discipline as task selectors: the model must never invent an id;
    when it does not know one it proposes the title as the user said it,
    and resolution (unique active owned goal) happens locally before any
    approval card is created.
    """
    keys = set(arguments)
    if keys == {"goal_id"}:
        return {"goal_id": _string(arguments.get("goal_id"), "goal_id", 180)}
    if keys == {"title"}:
        return {"title": _string(arguments.get("title"), "title", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of goal_id, title, query")


def _notification_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: known notification_id, or title/query.

    Same discipline as task/goal selectors: never an invented id; the
    title as the user said it resolves locally to one owned notification
    in an eligible status before any approval card exists.
    """
    keys = set(arguments)
    if keys == {"notification_id"}:
        return {"notification_id": _string(
            arguments.get("notification_id"), "notification_id", 180)}
    if keys == {"title"}:
        return {"title": _string(arguments.get("title"), "title", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of notification_id, title, query")


def _longtask_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: known longtask_id, or title/query.

    Same discipline as task/goal/notification selectors: never an
    invented id; the title as the user said it resolves locally to one
    owned long task in an eligible status before any approval card.
    """
    keys = set(arguments)
    if keys == {"longtask_id"}:
        return {"longtask_id": _string(
            arguments.get("longtask_id"), "longtask_id", 180)}
    if keys == {"title"}:
        return {"title": _string(arguments.get("title"), "title", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of longtask_id, title, query")


def _file_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: known file_id, or name/query as said.

    Same discipline as the other selectors: never an invented id; the
    name as the user said it resolves locally to one owned file.
    """
    keys = set(arguments)
    if keys == {"file_id"}:
        return {"file_id": _string(arguments.get("file_id"), "file_id", 180)}
    if keys == {"name"}:
        return {"name": _string(arguments.get("name"), "name", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of file_id, name, query")


def _approval_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: known approval_id, or action query as said.

    Same discipline as the other selectors: never an invented id; an
    action query resolves locally to one owned approval, and an
    ambiguous query fails closed instead of describing the wrong card.
    """
    keys = set(arguments)
    if keys == {"approval_id"}:
        return {"approval_id": _string(
            arguments.get("approval_id"), "approval_id", 180)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 200)}
    raise ToolError(f"{tool} needs exactly one of approval_id, query")


def _calendar_selector(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Exactly one selector: known event_id, or title/query as said.

    Same discipline as the other selectors: never an invented id; the
    title as the user said it resolves locally to one owned confirmed
    event that has not ended yet before any approval card exists.
    """
    keys = set(arguments)
    if keys == {"event_id"}:
        return {"event_id": _string(
            arguments.get("event_id"), "event_id", 180)}
    if keys == {"title"}:
        return {"title": _string(arguments.get("title"), "title", 500)}
    if keys == {"query"}:
        return {"query": _string(arguments.get("query"), "query", 500)}
    raise ToolError(f"{tool} needs exactly one of event_id, title, query")


def _calendar_location(value: Any, key: str) -> str:
    # Empty is a stated clear, not a missing value.
    if not isinstance(value, str) or len(value) > 500:
        raise ToolError(f"invalid tool field: {key}")
    return value.strip()


def _calendar_timezone(value: Any) -> str:
    timezone_name = _string(value, "expected_timezone", 100)
    try:
        get_zone(timezone_name)
    except ScheduleError as exc:
        raise ToolError("invalid tool field: expected_timezone") from exc
    return timezone_name


def _arguments(tool: str, arguments: Any, now: float) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ToolError("tool arguments must be an object")
    if tool == "memory.search":
        allowed = {"query"}
        if set(arguments) != allowed:
            raise ToolError("memory.search needs only query")
        return {"query": _string(arguments.get("query"), "query", 200)}
    if tool == "file.search":
        allowed = {"query", "file_id"}
        if not set(arguments) <= allowed or "query" not in arguments:
            raise ToolError("invalid file.search arguments")
        return {
            "query": _string(arguments.get("query"), "query", 200),
            "file_id": _string(arguments.get("file_id"), "file_id", 180, required=False),
        }
    if tool == "reminder.parse":
        if set(arguments) != {"text"}:
            raise ToolError("reminder.parse needs only text")
        return {"text": _string(arguments.get("text"), "text", 4000)}
    if tool == "notification.list":
        if not set(arguments) <= {"status", "query", "limit"}:
            raise ToolError("invalid notification.list arguments")
        status = arguments.get("status", "unread")
        if status not in {"unread", "snoozed", "read", "all"}:
            raise ToolError("invalid notification.list status")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"status": status, "query": query, "limit": limit}
    if tool in {"task.list", "goal.list"}:
        # Read-only listing: the model may only narrow by a status word
        # it was told, an optional title query, and a bounded limit.
        # It can never name another user or widen the projection.
        allowed_statuses = (
            {"open", "done", "cancelled", "all"} if tool == "task.list"
            else {"active", "completed", "archived", "all"}
        )
        if not set(arguments) <= {"status", "query", "limit"}:
            raise ToolError(f"invalid {tool} arguments")
        status = arguments.get(
            "status", "open" if tool == "task.list" else "active")
        if status not in allowed_statuses:
            raise ToolError(f"invalid {tool} status")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"status": status, "query": query, "limit": limit}
    if tool in {"memory.list", "file.list", "people.list", "preference.list"}:
        # Read-only listing: optional query + bounded limit only. The
        # model can never name another user, widen the projection, or
        # pull file contents / memory provenance through a list call.
        if not set(arguments) <= {"query", "limit"}:
            raise ToolError(f"invalid {tool} arguments")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"query": query, "limit": limit}
    if tool in {"approval.list", "longtask.list"}:
        # Read-only listing: status word + optional query + bounded
        # limit only. The model can never name another user, approve or
        # reject anything, or pull approval payloads / step text.
        allowed_statuses = (
            {"pending", "approved", "used", "expired", "invalidated", "rejected", "all"}
            if tool == "approval.list"
            else {"pending", "running", "paused", "interrupted",
                  "completed", "cancelled", "all"}
        )
        if not set(arguments) <= {"status", "query", "limit"}:
            raise ToolError(f"invalid {tool} arguments")
        status = arguments.get(
            "status", "pending" if tool == "approval.list" else "all")
        if status not in allowed_statuses:
            raise ToolError(f"invalid {tool} status")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"status": status, "query": query, "limit": limit}
    if tool == "promise.list":
        # Read-only listing: optional status word + query + bounded
        # limit only. The model can never name another user, create,
        # complete, or cancel a promise through a list call.
        if not set(arguments) <= {"status", "query", "limit"}:
            raise ToolError("invalid promise.list arguments")
        status = arguments.get("status", "all")
        if status not in {"pending", "completed", "cancelled", "all"}:
            raise ToolError("invalid promise.list status")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"status": status, "query": query, "limit": limit}
    if tool == "memory.history":
        # Read-only provenance: exact owned key + bounded limit only.
        # The model can never name another user, widen the projection,
        # or turn a history read into a correction/deletion.
        if not set(arguments) <= {"key", "limit"} or "key" not in arguments:
            raise ToolError("memory.history needs key and optional limit only")
        return {
            "key": _string(arguments.get("key"), "key", 120),
            "limit": _integer(arguments.get("limit", 20), "limit", 1, 20),
        }
    if tool == "task.history":
        # Read-only provenance: one owned task selector + bounded
        # limit only. The model can never name another user, a
        # history id, or turn a history read into an edit/deletion.
        if not set(arguments) <= {"task_id", "title", "query", "limit"}:
            raise ToolError("invalid task.history arguments")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items()
                   if k in {"task_id", "title", "query"}})
        limit = _integer(arguments.get("limit", 20), "limit", 1, 20)
        return {**selector, "limit": limit}
    if tool == "goal.history":
        # Read-only provenance: one owned goal selector + bounded
        # limit only. The model can never name another user, a
        # history id, or turn a history read into an edit/deletion.
        if not set(arguments) <= {"goal_id", "title", "query", "limit"}:
            raise ToolError("invalid goal.history arguments")
        selector = _goal_selector(
            tool, {k: v for k, v in arguments.items()
                   if k in {"goal_id", "title", "query"}})
        limit = _integer(arguments.get("limit", 20), "limit", 1, 20)
        return {**selector, "limit": limit}
    if tool == "longtask.detail":
        # Read-only detail: one owned long-task selector only. The
        # model can never name another user or turn a detail read
        # into starting/advancing steps.
        return _longtask_selector(tool, arguments)
    if tool == "longtask.history":
        # Read-only provenance: one owned long-task selector +
        # bounded limit only. The model can never name another
        # user, a history id, or turn a history read into a step.
        if not set(arguments) <= {"longtask_id", "title", "query", "limit"}:
            raise ToolError("invalid longtask.history arguments")
        selector = _longtask_selector(
            tool, {k: v for k, v in arguments.items()
                   if k in {"longtask_id", "title", "query"}})
        limit = _integer(arguments.get("limit", 20), "limit", 1, 20)
        return {**selector, "limit": limit}
    if tool == "task.detail":
        # Read-only detail: one owned task selector only, any status.
        # The model can never name another user or turn a detail read
        # into a mutation.
        return _task_selector(tool, arguments)
    if tool == "goal.detail":
        # Read-only detail: one owned goal selector only, any status.
        return _goal_selector(tool, arguments)
    if tool == "calendar.detail":
        # Read-only detail: one owned calendar-event selector only,
        # any status. The model can never name another user, a
        # provider, or turn a detail read into an edit/cancellation.
        return _calendar_selector(tool, arguments)
    if tool == "memory.detail":
        # Read-only detail: exact owned key only. The model can never
        # name another user or turn a detail read into a correction.
        if set(arguments) != {"key"}:
            raise ToolError("memory.detail needs key only")
        return {"key": _string(arguments.get("key"), "key", 120)}
    if tool == "memory.derivatives":
        # Read-only provenance: exact owned key + bounded limit +
        # optional include_inactive flag only. The model can never
        # name another user, a derivative/reference id, or turn this
        # read into a deletion/invalidation.
        if not set(arguments) <= {"key", "limit", "include_inactive"} \
                or "key" not in arguments:
            raise ToolError(
                "memory.derivatives needs key and optional "
                "limit/include_inactive only")
        include_inactive = arguments.get("include_inactive", False)
        if not isinstance(include_inactive, bool):
            raise ToolError(
                "memory.derivatives include_inactive must be a boolean")
        return {
            "key": _string(arguments.get("key"), "key", 120),
            "limit": _integer(arguments.get("limit", 20), "limit", 1, 50),
            "include_inactive": include_inactive,
        }
    if tool == "memory.review":
        # Read-only review queue: bounded limit only. The model can
        # never name a user, a derivative/reference id, or turn this
        # read into resolving/cancelling a linked item.
        if not set(arguments) <= {"limit"}:
            raise ToolError("invalid memory.review arguments")
        return {"limit": _integer(arguments.get("limit", 20),
                                   "limit", 1, 50)}
    if tool == "file.detail":
        # Read-only detail: one owned file selector only; content,
        # hashes, and overviews never leave through a detail read.
        return _file_selector(tool, arguments)
    if tool == "file.summarise":
        # Read-only extractive summary: one owned file selector plus
        # an optional bounded length only. The model can never name
        # another user, widen into a full extraction/export, or turn
        # the summary into a deletion or a send.
        if not set(arguments) <= {"file_id", "name", "query", "max_items",
                                  "focus", "language"}:
            raise ToolError("invalid file.summarise arguments")
        selector = _file_selector(
            tool, {k: v for k, v in arguments.items()
                   if k not in {"max_items", "focus", "language"}})
        focus = arguments.get("focus")
        if focus is not None:
            focus = _string(focus, "focus", 200)
            if any(ord(c) < 32 for c in focus):
                raise ToolError("focus must not contain control characters")
        language = arguments.get("language", "auto")
        # isinstance first: unhashable model JSON (list/dict) must
        # fail closed as ToolError, not crash on set membership.
        if not isinstance(language, str) or language not in {"ar", "en", "auto"}:
            raise ToolError("language must be ar, en, or auto")
        return {**selector, "max_items": _integer(
            arguments.get("max_items", 5), "max_items", 1, 20),
            "focus": focus, "language": language}
    if tool == "notification.detail":
        # Read-only detail: one owned notification selector only, any
        # status; never snoozes or marks read.
        return _notification_selector(tool, arguments)
    if tool == "approval.detail":
        # Read-only detail: one owned approval selector only; the
        # model can never approve, reject, or execute through a read.
        return _approval_selector(tool, arguments)
    if tool == "approval.cancel":
        # Proposal form: one selector only (known approval_id, or the
        # action query as the user said it); the model never names an
        # expected_* field. Local review resolves exactly one pending
        # or approved-but-unexecuted unexpired owned approval and pins
        # approval_id + expected_action + expected_created_at +
        # expected_status into the approval payload; that pinned form
        # is re-validated here. A pre-status pin (no expected_status)
        # means the card was pending when reviewed.
        if set(arguments) in ({"approval_id", "expected_action",
                               "expected_created_at"},
                              {"approval_id", "expected_action",
                               "expected_created_at", "expected_status"}):
            status = arguments.get("expected_status", "pending")
            if status not in {"pending", "approved"}:
                raise ToolError("invalid tool field: expected_status")
            created = arguments.get("expected_created_at")
            if isinstance(created, bool) \
                    or not isinstance(created, (int, float)) \
                    or not math.isfinite(created) or created < 0:
                raise ToolError(
                    "invalid tool field: expected_created_at")
            return {
                "approval_id": _string(
                    arguments.get("approval_id"), "approval_id", 180),
                "expected_action": _string(
                    arguments.get("expected_action"),
                    "expected_action", 200),
                "expected_created_at": float(created),
                "expected_status": status,
            }
        return _approval_selector(tool, arguments)
    if tool == "brief.outbox":
        # Read-only delivery ledger: status word + bounded limit only.
        # No brief content exists in the outbox to widen into.
        if not set(arguments) <= {"status", "limit"}:
            raise ToolError("invalid brief.outbox arguments")
        status = arguments.get("status", "all")
        if status not in {"pending", "claimed", "all"}:
            raise ToolError("invalid brief.outbox status")
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"status": status, "limit": limit}
    if tool == "followup.local":
        # Read-only missed-items window: bounded days + limit only.
        # The model can never name a user or turn this into a send.
        if not set(arguments) <= {"days", "limit"}:
            raise ToolError("invalid followup.local arguments")
        return {
            "days": _integer(arguments.get("days", 7), "days", 1, 90),
            "limit": _integer(arguments.get("limit", 20), "limit", 1, 50),
        }
    if tool == "upcoming.local":
        # Read-only upcoming window: bounded days + limit only.
        # The model can never name a user or turn this into a send.
        if not set(arguments) <= {"days", "limit"}:
            raise ToolError("invalid upcoming.local arguments")
        return {
            "days": _integer(arguments.get("days", 7), "days", 1, 90),
            "limit": _integer(arguments.get("limit", 20), "limit", 1, 50),
        }
    if tool == "calendar.list":
        # Read-only local calendar window: bounded days + limit only.
        # The model can never name a user, a provider, or an event id.
        if not set(arguments) <= {"days", "limit"}:
            raise ToolError("invalid calendar.list arguments")
        return {
            "days": _integer(arguments.get("days", 7), "days", 1, 90),
            "limit": _integer(arguments.get("limit", 20), "limit", 1, 50),
        }
    if tool == "conversation.history":
        # Read-only slice of the opt-in stored turns: bounded limit
        # only. The model can never name a user or widen into the
        # raw context stored beside a turn.
        if not set(arguments) <= {"limit"}:
            raise ToolError("invalid conversation.history arguments")
        return {"limit": _integer(arguments.get("limit", 10),
                                   "limit", 1, 20)}
    if tool == "conversation.search":
        # Read-only text search over the opt-in stored turns: one
        # bounded query + limit only, never a user selector.
        if not set(arguments) <= {"query", "limit"} \
                or "query" not in arguments:
            raise ToolError("conversation.search needs query only")
        return {
            "query": _string(arguments.get("query"), "query", 200),
            "limit": _integer(arguments.get("limit", 10),
                              "limit", 1, 20),
        }
    if tool == "audit.list":
        # Read-only audit slice: optional event query + bounded limit
        # only. Hashes and raw event data never leave the store.
        if not set(arguments) <= {"query", "limit"}:
            raise ToolError("invalid audit.list arguments")
        query = arguments.get("query")
        if query is not None:
            query = _string(query, "query", 200)
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {"query": query, "limit": limit}
    if tool in {"brief.local", "brief.schedule", "notification.preferences",
                "conversation.preferences", "data.summary"}:
        if arguments:
            raise ToolError(f"{tool} takes no arguments")
        return {}
    if tool == "notification.preferences.set":
        # Proposal form: any subset of quiet_enabled / quiet_start /
        # quiet_end / timezone the user stated (times as "HH:MM");
        # local review pins the full resolved state (current values
        # for unstated fields, times as minutes) into the approval
        # payload, and that pinned form is re-validated here at
        # execution. The model can never name a user or a deferral.
        allowed = {"quiet_enabled", "quiet_start", "quiet_end", "timezone"}
        if not arguments or not set(arguments) <= allowed:
            raise ToolError(
                "notification.preferences.set needs quiet_enabled, "
                "quiet_start, quiet_end and/or timezone only")
        result: dict[str, Any] = {}
        if "quiet_enabled" in arguments:
            if not isinstance(arguments["quiet_enabled"], bool):
                raise ToolError(
                    "notification.preferences.set quiet_enabled must be "
                    "a boolean")
            result["quiet_enabled"] = arguments["quiet_enabled"]
        for key in ("quiet_start", "quiet_end"):
            if key not in arguments:
                continue
            value = arguments[key]
            if value is None:
                result[key] = None
            elif isinstance(value, int) and not isinstance(value, bool):
                if not 0 <= value <= 1439:
                    raise ToolError(f"invalid {key}")
                result[key] = value
            elif isinstance(value, str):
                parts = value.strip().split(":")
                if len(parts) != 2 or not all(
                        p.isdigit() and len(p) == 2 for p in parts):
                    raise ToolError(f"{key} must be HH:MM")
                hour, minute = int(parts[0]), int(parts[1])
                if hour > 23 or minute > 59:
                    raise ToolError(f"{key} must be HH:MM")
                result[key] = hour * 60 + minute
            else:
                raise ToolError(f"{key} must be HH:MM")
        if ("quiet_start" in result) != ("quiet_end" in result):
            raise ToolError(
                "quiet_start and quiet_end must be provided together")
        if result.get("quiet_start") is not None and \
                result.get("quiet_start") == result.get("quiet_end"):
            raise ToolError("quiet start and end must differ")
        if "timezone" in arguments:
            timezone = _string(arguments["timezone"], "timezone", 64)
            try:
                get_zone(timezone)
            except ScheduleError as exc:
                raise ToolError(str(exc)) from exc
            result["timezone"] = timezone.strip()
        return result
    if tool == "notification.type.set":
        # Proposal form: kind (task/brief) plus any subset of enabled /
        # digest_after_minutes / frequency_cap / window_minutes the user
        # stated. Local review pins the full target plus the expected
        # current state (expected_*); that pinned form is re-validated
        # here at execution. The model can never name a user, a channel,
        # or channel consent — delivery stays in-app only.
        fields = {"enabled", "digest_after_minutes", "frequency_cap",
                  "window_minutes"}
        expected = {"expected_" + f for f in fields}
        allowed = {"kind"} | fields | expected
        if not set(arguments) <= allowed or "kind" not in arguments:
            raise ToolError(
                "notification.type.set needs kind and enabled, "
                "digest_after_minutes, frequency_cap and/or "
                "window_minutes only")
        if arguments["kind"] not in ("task", "brief"):
            raise ToolError("notification.type.set kind must be task or brief")
        if set(arguments) & expected and not (
                expected <= set(arguments) and fields <= set(arguments)):
            raise ToolError("notification.type.set pinned form is incomplete")
        if not (set(arguments) & fields):
            raise ToolError(
                "notification.type.set needs at least one stated control")
        bounds = {"digest_after_minutes": (0, 7 * 24 * 60),
                  "frequency_cap": (0, 1000),
                  "window_minutes": (1, 7 * 24 * 60)}
        result: dict[str, Any] = {"kind": arguments["kind"]}
        for key in sorted(fields | expected):
            if key not in arguments:
                continue
            base_key = key.removeprefix("expected_")
            if base_key == "enabled":
                if not isinstance(arguments[key], bool):
                    raise ToolError(
                        f"notification.type.set {key} must be a boolean")
                result[key] = arguments[key]
            else:
                lo, hi = bounds[base_key]
                result[key] = _integer(arguments[key], key, lo, hi)
        # No brief-cap bound here: normalization has no owner, so it
        # cannot tell an explicitly restated unchanged legacy cap from
        # a new over-bound one. Owner-scoped local review (service)
        # makes that distinction and the store enforces it at save.
        return result
    if tool == "conversation.preferences.set":
        # Proposal form: any subset of enabled / max_turns /
        # clear_history the user stated; local review pins the full
        # resolved state (current values for unstated fields,
        # clear_history defaulting to False so history is never wiped
        # by omission) into the approval payload, and that pinned form
        # is re-validated here at execution. The model can never name
        # a user or read stored turns through this tool.
        allowed = {"enabled", "max_turns", "clear_history"}
        if not arguments or not set(arguments) <= allowed:
            raise ToolError(
                "conversation.preferences.set needs enabled, max_turns "
                "and/or clear_history only")
        result: dict[str, Any] = {}
        if "enabled" in arguments:
            if not isinstance(arguments["enabled"], bool):
                raise ToolError(
                    "conversation.preferences.set enabled must be "
                    "a boolean")
            result["enabled"] = arguments["enabled"]
        if "max_turns" in arguments:
            result["max_turns"] = _integer(
                arguments["max_turns"], "max_turns", 1, 100)
        if "clear_history" in arguments:
            if not isinstance(arguments["clear_history"], bool):
                raise ToolError(
                    "conversation.preferences.set clear_history must be "
                    "a boolean")
            result["clear_history"] = arguments["clear_history"]
        return result
    if tool == "brief.schedule.set":
        # Proposal form is {enabled} plus an optional interval the user
        # stated; local review pins the exact interval (the current one
        # when unstated) into the approval payload, and that normalized
        # form is re-validated here at execution. The model can never
        # name next_at, a user, or an unbounded interval.
        if not {"enabled"} <= set(arguments) <= {"enabled", "interval_minutes"}:
            raise ToolError(
                "brief.schedule.set needs enabled and optional interval_minutes")
        enabled = arguments.get("enabled")
        if not isinstance(enabled, bool):
            raise ToolError("brief.schedule.set enabled must be a boolean")
        result = {"enabled": enabled}
        if "interval_minutes" in arguments:
            interval = arguments.get("interval_minutes")
            if not isinstance(interval, int) or isinstance(interval, bool) \
                    or interval not in BRIEF_INTERVAL_OPTIONS:
                raise ToolError(
                    "brief.schedule.set interval_minutes must be one of "
                    + "/".join(str(o) for o in BRIEF_INTERVAL_OPTIONS))
            result["interval_minutes"] = interval
        return result
    if tool == "occurrence.list":
        # One owned task selector plus optional status/limit only; the
        # model can never name another user or pull occurrence keys.
        if not set(arguments) <= {"task_id", "title", "query", "status", "limit"}:
            raise ToolError("invalid occurrence.list arguments")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items()
                   if k in {"task_id", "title", "query"}})
        status = arguments.get("status", "all")
        if status not in {"pending", "fired", "completed", "cancelled", "all"}:
            raise ToolError("invalid occurrence.list status")
        limit = _integer(arguments.get("limit", 20), "limit", 1, 50)
        return {**selector, "status": status, "limit": limit}
    if tool in {"occurrence.complete", "occurrence.cancel",
                "occurrence.reschedule"}:
        # Proposal form: one task selector, an optional exact
        # occurrence_due_at the user stated (omitted means the series'
        # current occurrence), and for reschedule a future new_due_at.
        # The model never names an occurrence_key; local review pins
        # task_id + occurrence_key + due_at into the approval payload,
        # and that pinned form is re-validated here at execution.
        pinned = {"task_id", "occurrence_key", "due_at"}
        if tool == "occurrence.reschedule":
            pinned = pinned | {"new_due_at"}
        if set(arguments) == pinned:
            result = {
                "task_id": _string(arguments.get("task_id"), "task_id", 180),
                "occurrence_key": _string(
                    arguments.get("occurrence_key"), "occurrence_key", 300),
                "due_at": _epoch(arguments.get("due_at"), "due_at", now),
            }
            if tool == "occurrence.reschedule":
                result["new_due_at"] = _epoch(
                    arguments.get("new_due_at"), "new_due_at", now,
                    future=True)
                if result["new_due_at"] == result["due_at"]:
                    raise ToolError(
                        "occurrence.reschedule new_due_at is unchanged",
                        "no_change")
            return result
        allowed = {"task_id", "title", "query", "occurrence_due_at"}
        if tool == "occurrence.reschedule":
            allowed = allowed | {"new_due_at"}
            if "new_due_at" not in arguments:
                raise ToolError("occurrence.reschedule needs new_due_at")
        if not set(arguments) <= allowed:
            raise ToolError(f"invalid {tool} arguments")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items()
                   if k in {"task_id", "title", "query"}})
        result = dict(selector)
        if "occurrence_due_at" in arguments:
            result["occurrence_due_at"] = _epoch(
                arguments.get("occurrence_due_at"), "occurrence_due_at", now)
        if tool == "occurrence.reschedule":
            result["new_due_at"] = _epoch(
                arguments.get("new_due_at"), "new_due_at", now, future=True)
            if result.get("occurrence_due_at") == result["new_due_at"]:
                raise ToolError(
                    "occurrence.reschedule new_due_at is unchanged",
                    "no_change")
        return result
    if tool == "task.create":
        allowed = {
            "title", "due_at", "repeat_minutes", "recurrence", "timezone",
            "list_name", "priority", "position", "idempotency_key",
        }
        if not set(arguments) <= allowed or not {"title", "due_at"} <= set(arguments):
            raise ToolError("invalid task.create arguments")
        due_at = arguments.get("due_at")
        if isinstance(due_at, bool) or not isinstance(due_at, (str, int, float)):
            raise ToolError("invalid task due_at")
        parsed_due = parse_datetime(due_at, now)
        if not math.isfinite(parsed_due):
            raise ToolError("invalid task due_at")
        repeat = _integer(arguments.get("repeat_minutes", 0), "repeat_minutes", 0, MAX_REPEAT_MINUTES)
        recurrence = arguments.get("recurrence")
        if recurrence is not None and (not isinstance(recurrence, str) or len(recurrence) > 30):
            raise ToolError("invalid recurrence")
        timezone_name = _string(arguments.get("timezone", DEFAULT_TIMEZONE), "timezone", 100)
        list_name = _string(arguments.get("list_name", "personal"), "list_name", 80)
        priority = _integer(arguments.get("priority", 0), "priority", -100, 100)
        position = arguments.get("position")
        if position is not None:
            position = _integer(position, "position", 0, 1_000_000)
        idempotency_key = arguments.get("idempotency_key")
        if idempotency_key is not None:
            idempotency_key = _string(idempotency_key, "idempotency_key", 200)
        return {
            "title": _string(arguments.get("title"), "title", 500),
            "due_at": parsed_due,
            "repeat_minutes": repeat,
            "recurrence": recurrence,
            "timezone": timezone_name,
            "list_name": list_name,
            "priority": priority,
            "position": position,
            "idempotency_key": idempotency_key,
        }
    if tool == "calendar.update":
        # Proposal form is one selector plus at least one stated field
        # (new_title and/or new_location; empty new_location clears):
        # the model never pins what it saw, and never proposes a time,
        # status, description, or conflict override here. Local review
        # resolves the confirmed event and pins its exact title,
        # location, and times into the approval payload; that pinned
        # form is re-validated here at execution, so an event renamed,
        # relocated, or moved after the card is not edited in a state
        # the user never approved.
        keys = set(arguments)
        selectors = keys & {"event_id", "title", "query"}
        if keys == {"event_id", "expected_title", "expected_location",
                    "expected_start_at", "expected_end_at",
                    "expected_timezone", "new_title", "new_location"}:
            pinned = {}
            for key in ("expected_start_at", "expected_end_at"):
                value = arguments.get(key)
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)) or not math.isfinite(value):
                    raise ToolError(f"invalid calendar.update {key}")
                pinned[key] = float(value)
            return {
                "event_id": _string(
                    arguments.get("event_id"), "event_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 200),
                "expected_location": _calendar_location(
                    arguments.get("expected_location"), "expected_location"),
                **pinned,
                "expected_timezone": _calendar_timezone(
                    arguments.get("expected_timezone")),
                "new_title": _string(
                    arguments.get("new_title"), "new_title", 200),
                "new_location": _calendar_location(
                    arguments.get("new_location"), "new_location"),
            }
        if (len(selectors) != 1
                or not keys <= selectors | {"new_title", "new_location"}
                or not keys & {"new_title", "new_location"}):
            raise ToolError(
                "calendar.update needs one selector plus stated "
                "new_title and/or new_location")
        selector = _calendar_selector(
            tool, {key: arguments[key] for key in selectors})
        proposal = dict(selector)
        if "new_title" in arguments:
            proposal["new_title"] = _string(
                arguments.get("new_title"), "new_title", 200)
        if "new_location" in arguments:
            proposal["new_location"] = _calendar_location(
                arguments.get("new_location"), "new_location")
        return proposal
    if tool == "calendar.reschedule":
        # Proposal form is one selector plus the stated new start/end
        # (and optional stated timezone): the model never pins what it
        # saw. Local review resolves the confirmed event and pins its
        # exact title/current times into the approval payload; that
        # normalized form is re-validated here at execution, so an
        # event renamed or moved after the card is not rescheduled in
        # a state the user never approved.
        keys = set(arguments)
        selectors = keys & {"event_id", "title", "query"}
        if keys == {"event_id", "expected_title", "expected_start_at",
                    "expected_end_at", "expected_timezone",
                    "new_start_at", "new_end_at", "timezone"}:
            pinned = {}
            for key in ("expected_start_at", "expected_end_at",
                        "new_start_at", "new_end_at"):
                value = arguments.get(key)
                if isinstance(value, bool) or not isinstance(
                        value, (int, float)) or not math.isfinite(value):
                    raise ToolError(f"invalid calendar.reschedule {key}")
                pinned[key] = float(value)
            if (pinned["new_end_at"] <= pinned["new_start_at"]
                    or pinned["new_end_at"] - pinned["new_start_at"]
                    > MAX_CALENDAR_EVENT_SECONDS
                    or pinned["new_end_at"] <= now):
                raise ToolError("invalid calendar.reschedule duration")
            timezone_name = _string(
                arguments.get("timezone"), "timezone", 100)
            expected_timezone = _string(
                arguments.get("expected_timezone"),
                "expected_timezone", 100)
            try:
                get_zone(timezone_name)
                get_zone(expected_timezone)
            except ScheduleError as exc:
                raise ToolError("invalid timezone") from exc
            return {
                "event_id": _string(
                    arguments.get("event_id"), "event_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 500),
                **pinned,
                "expected_timezone": expected_timezone,
                "timezone": timezone_name,
            }
        if len(selectors) != 1 or not keys <= (
                selectors | {"new_start_at", "new_end_at", "timezone"}) or not {
                "new_start_at", "new_end_at"} <= keys:
            raise ToolError(
                "calendar.reschedule needs one selector plus stated "
                "new_start_at and new_end_at")
        selector = _calendar_selector(
            tool, {key: arguments[key] for key in selectors})
        new_start = _epoch(arguments.get("new_start_at"), "new_start_at", now)
        new_end = _epoch(arguments.get("new_end_at"), "new_end_at", now)
        if (new_end <= new_start
                or new_end - new_start > MAX_CALENDAR_EVENT_SECONDS
                or new_end <= now):
            raise ToolError("invalid calendar.reschedule duration")
        # An unstated timezone is None, never a default: review pins
        # the event's own timezone, so moving an event cannot silently
        # rewrite its timezone to a default the user never asked for.
        if "timezone" in arguments:
            timezone_name = _string(
                arguments.get("timezone"), "timezone", 100)
            try:
                get_zone(timezone_name)
            except ScheduleError as exc:
                raise ToolError("invalid timezone") from exc
        else:
            timezone_name = None
        return {**selector, "new_start_at": new_start,
                "new_end_at": new_end, "timezone": timezone_name}
    if tool == "calendar.cancel":
        # Proposal form is one selector only: the model never pins
        # what it saw. Local review resolves the confirmed event and
        # pins its exact title/start into the approval payload; that
        # normalized form is re-validated here at execution, so an
        # event renamed or moved after the card is not cancelled in a
        # state the user never approved.
        if set(arguments) == {"event_id", "expected_title",
                              "expected_start_at"}:
            start = arguments.get("expected_start_at")
            if isinstance(start, bool) or not isinstance(
                    start, (int, float)) or not math.isfinite(start):
                raise ToolError("invalid calendar.cancel expected_start_at")
            return {
                "event_id": _string(
                    arguments.get("event_id"), "event_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 500),
                "expected_start_at": float(start),
            }
        return _calendar_selector(tool, arguments)
    if tool == "calendar.create":
        # The model proposes only what the user stated: title, start,
        # end, and optionally timezone/location/description.  Never an
        # id, user, provider, status, buffer, or conflict override --
        # an overlapping confirmed event fails closed at execution
        # instead of being double-booked behind the approval card.
        allowed = {"title", "start_at", "end_at", "timezone", "location",
                   "description"}
        if not set(arguments) <= allowed or not {
                "title", "start_at", "end_at"} <= set(arguments):
            raise ToolError("invalid calendar.create arguments")
        start_at = _epoch(arguments.get("start_at"), "start_at", now)
        end_at = _epoch(arguments.get("end_at"), "end_at", now)
        if end_at <= start_at or end_at - start_at > MAX_CALENDAR_EVENT_SECONDS:
            raise ToolError("invalid calendar.create duration")
        if end_at <= now:
            raise ToolError("calendar.create end_at must be in the future")
        timezone_name = _string(
            arguments.get("timezone", DEFAULT_TIMEZONE), "timezone", 100)
        try:
            get_zone(timezone_name)
        except ScheduleError as exc:
            raise ToolError("invalid timezone") from exc
        location = arguments.get("location", "")
        description = arguments.get("description", "")
        if not isinstance(location, str) or len(location) > 500:
            raise ToolError("invalid tool field: location")
        if not isinstance(description, str) or len(description) > 2000:
            raise ToolError("invalid tool field: description")
        return {
            "title": _string(arguments.get("title"), "title", 200),
            "start_at": start_at,
            "end_at": end_at,
            "timezone": timezone_name,
            "location": location.strip(),
            "description": description.strip(),
        }
    if tool == "reminder.create":
        # Proposal form is exactly {"text"}: the user's reminder sentence
        # as they said it.  The deterministic local parser -- never the
        # model -- decides the title, due time and recurrence, so an
        # approximate time («بكرا الصبح») cannot become an invented clock
        # time.  The normalized form below is what an approval payload
        # carries and what execution re-validates.
        if set(arguments) == {"text"}:
            text = _string(arguments.get("text"), "text", 4000)
            try:
                parsed = parse_reminder(text, now)
            except Exception as exc:  # parser/scheduling failure: fail closed
                raise ToolError("reminder.create text is not parseable") from exc
            if parsed is None or parsed.get("needs_title") or not parsed.get("title"):
                raise ToolError(
                    "reminder.create text has no parseable time and title")
            return {
                "title": parsed["title"],
                "due_at": float(parsed["due_at"]),
                "repeat_minutes": int(parsed["repeat_minutes"]),
                "recurrence": parsed["recurrence"],
                "timezone": parsed["timezone"],
            }
        if set(arguments) != {
            "title", "due_at", "repeat_minutes", "recurrence", "timezone",
        }:
            raise ToolError("reminder.create needs only text")
        due_at = arguments.get("due_at")
        if isinstance(due_at, bool) or not isinstance(due_at, (str, int, float)):
            raise ToolError("invalid reminder due_at")
        parsed_due = parse_datetime(due_at, now)
        if not math.isfinite(parsed_due) or parsed_due <= now:
            raise ToolError("reminder.create due_at must be in the future")
        repeat = _integer(
            arguments.get("repeat_minutes"), "repeat_minutes",
            0, MAX_REPEAT_MINUTES)
        recurrence = arguments.get("recurrence")
        if recurrence not in {"none", "interval", "daily", "weekly"}:
            raise ToolError("invalid recurrence")
        if (
            (recurrence == "none" and repeat != 0)
            or (recurrence == "interval" and repeat <= 0)
            or (recurrence == "daily" and repeat != 1_440)
            or (recurrence == "weekly" and repeat != 10_080)
        ):
            raise ToolError("recurrence and repeat_minutes disagree")
        timezone_name = _string(arguments.get("timezone"), "timezone", 100)
        try:
            get_zone(timezone_name)
        except ScheduleError as exc:
            raise ToolError("invalid timezone") from exc
        return {
            "title": _string(arguments.get("title"), "title", 500),
            "due_at": parsed_due,
            "repeat_minutes": repeat,
            "recurrence": recurrence,
            "timezone": timezone_name,
        }
    if tool in {"task.complete", "reminder.cancel"}:
        return _task_selector(tool, arguments)
    if tool == "task.delete":
        # Proposal form is one selector only: the model never pins
        # what it saw. Local review resolves the task (any status)
        # and pins its exact title/status into the approval payload;
        # that normalized form is re-validated here at execution, so
        # a task renamed or completed after the card is not deleted
        # in a state the user never approved.
        pinned = {"task_id", "expected_title", "expected_status"}
        summary_keys = {"expected_history_count",
                        "expected_history_latest_id",
                        "expected_occurrence_counts"}
        if set(arguments) == pinned or set(arguments) == pinned | summary_keys:
            status = arguments.get("expected_status")
            if status not in {"pending", "fired", "done", "cancelled"}:
                raise ToolError("invalid task.delete expected_status")
            result = {
                "task_id": _string(arguments.get("task_id"), "task_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 500),
                "expected_status": status,
            }
            if summary_keys <= set(arguments):
                counts = arguments.get("expected_occurrence_counts")
                if not isinstance(counts, dict) or set(counts) != {
                        "completed", "cancelled", "fired", "pending",
                        "other"}:
                    raise ToolError(
                        "invalid task.delete expected_occurrence_counts")
                result["expected_history_count"] = _integer(
                    arguments.get("expected_history_count"),
                    "expected_history_count", 0, 10**9)
                result["expected_history_latest_id"] = _integer(
                    arguments.get("expected_history_latest_id"),
                    "expected_history_latest_id", 0, 10**18)
                result["expected_occurrence_counts"] = {
                    key: _integer(counts.get(key), key, 0, 10**9)
                    for key in ("completed", "cancelled", "fired",
                                "pending", "other")}
            return result
        return _task_selector(tool, arguments)
    if tool == "task.undo":
        # Proposal form is one selector only: the model never names a
        # history row. Local review resolves the task and pins the
        # exact history_id it would undo into the approval payload;
        # that normalized form is re-validated here at execution.
        if set(arguments) == {"task_id", "history_id"}:
            return {
                "task_id": _string(arguments.get("task_id"), "task_id", 180),
                "history_id": _integer(
                    arguments.get("history_id"), "history_id", 1, 10**18),
            }
        return _task_selector(tool, arguments)
    if tool == "task.reschedule":
        allowed = {"task_id", "title", "query", "due_at"}
        if not set(arguments) <= allowed or "due_at" not in arguments:
            raise ToolError("invalid task.reschedule arguments")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items() if k != "due_at"})
        due_at = arguments.get("due_at")
        if isinstance(due_at, bool) or not isinstance(due_at, (str, int, float)):
            raise ToolError("invalid task due_at")
        parsed_due = parse_datetime(due_at, now)
        if not math.isfinite(parsed_due) or parsed_due <= now:
            raise ToolError("task.reschedule due_at must be in the future")
        return {**selector, "due_at": parsed_due}
    if tool == "task.reopen":
        # Reopening needs a future due_at the user stated: a finished
        # task's old due time is in the past, and reopening onto it
        # would fire immediately -- an invented schedule.
        allowed = {"task_id", "title", "query", "due_at"}
        if not set(arguments) <= allowed or "due_at" not in arguments:
            raise ToolError("invalid task.reopen arguments")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items() if k != "due_at"})
        due_at = arguments.get("due_at")
        if isinstance(due_at, bool) or not isinstance(due_at, (str, int, float)):
            raise ToolError("invalid task due_at")
        parsed_due = parse_datetime(due_at, now)
        if not math.isfinite(parsed_due) or parsed_due <= now:
            raise ToolError("task.reopen due_at must be in the future")
        return {**selector, "due_at": parsed_due}
    if tool == "task.rename":
        # Selector names the current task; new_title is distinct so the
        # model cannot confuse which title identifies and which replaces.
        if "new_title" not in arguments:
            raise ToolError("task.rename needs new_title")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items() if k != "new_title"})
        return {**selector,
                "new_title": _string(arguments.get("new_title"),
                                     "new_title", 500)}
    if tool == "task.update":
        # Selector names the open task; priority/list_name are the
        # only editable fields here (title is task.rename, due time
        # is task.reschedule, status has its own tools). At least
        # one field the user stated is required -- an empty update
        # would be a card that changes nothing.
        if not {"priority", "list_name"} & set(arguments):
            raise ToolError("task.update needs priority and/or list_name")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items()
                   if k not in {"priority", "list_name"}})
        result = dict(selector)
        if "priority" in arguments:
            result["priority"] = _integer(
                arguments.get("priority"), "priority", -100, 100)
        if "list_name" in arguments:
            result["list_name"] = _string(
                arguments.get("list_name"), "list_name", 80)
        return result
    if tool == "task.repeat":
        # Selector names the open task; recurrence is the stated
        # change. repeat_minutes is derived for none/daily/weekly
        # (and must agree when supplied, mirroring reminder.create)
        # and required only for a custom interval, so the model
        # cannot propose a contradictory pair an approved card
        # could never execute.
        if "recurrence" not in arguments:
            raise ToolError("task.repeat needs recurrence")
        selector = _task_selector(
            tool, {k: v for k, v in arguments.items()
                   if k not in {"recurrence", "repeat_minutes"}})
        recurrence = arguments.get("recurrence")
        if recurrence not in {"none", "interval", "daily", "weekly"}:
            raise ToolError("invalid recurrence")
        derived = {"none": 0, "daily": 1_440, "weekly": 10_080}
        if recurrence == "interval":
            repeat = _integer(
                arguments.get("repeat_minutes"), "repeat_minutes",
                1, MAX_REPEAT_MINUTES)
        else:
            repeat = derived[recurrence]
            if "repeat_minutes" in arguments and _integer(
                    arguments.get("repeat_minutes"), "repeat_minutes",
                    0, MAX_REPEAT_MINUTES) != repeat:
                raise ToolError("recurrence and repeat_minutes disagree")
        return {**selector, "recurrence": recurrence,
                "repeat_minutes": repeat}
    if tool == "people.detail":
        # Read-only detail: one exact owned selector only (name,
        # alias, or known id as the user named them). The model can
        # never name another user, widen the projection, or turn a
        # detail read into an add/update/merge/delete/contact.
        if set(arguments) != {"person"}:
            raise ToolError("invalid people.detail arguments")
        return {"person": _person_selector(arguments.get("person"))}
    if tool == "people.delete":
        # Proposal: one selector as the user named them (exact
        # name/alias or known id); review pins id+name+aliases.
        if set(arguments) == {"person_id", "expected_name",
                              "expected_aliases"}:
            aliases = arguments.get("expected_aliases")
            if (not isinstance(aliases, list)
                    or len(aliases) > MAX_ALIASES_PER_PERSON):
                raise ToolError("invalid people.delete expected_aliases")
            clean = [_person_selector(a) for a in aliases]
            if len({identity(a) for a in clean}) != len(clean):
                raise ToolError("invalid people.delete expected_aliases")
            return {
                "person_id": _person_selector(arguments.get("person_id")),
                "expected_name": _person_selector(
                    arguments.get("expected_name")),
                "expected_aliases": clean,
            }
        if set(arguments) != {"person"}:
            raise ToolError("invalid people.delete arguments")
        return {"person": _person_selector(arguments.get("person"))}
    if tool == "people.merge":
        # Proposal form: target + 1-5 source selectors as the user
        # named them (exact name/alias or a known id); the model
        # never supplies expected_* pins. Local review resolves and
        # pins the exact identities; that pinned form is re-validated
        # here at execution.
        if set(arguments) == {"target", "sources"} and isinstance(
                arguments.get("target"), dict):
            sources = arguments.get("sources")
            if not isinstance(sources, list) or not 1 <= len(sources) <= 5:
                raise ToolError("invalid people.merge sources")
            pinned_sources = [_pinned_person(item, "sources")
                              for item in sources]
            target = _pinned_person(arguments.get("target"), "target")
            ids = [item["person_id"] for item in pinned_sources]
            if target["person_id"] in ids or len(set(ids)) != len(ids):
                raise ToolError("people.merge target and sources must differ")
            return {"target": target, "sources": pinned_sources}
        if set(arguments) != {"target", "sources"}:
            raise ToolError("invalid people.merge arguments")
        sources = arguments.get("sources")
        if not isinstance(sources, list) or not 1 <= len(sources) <= 5:
            raise ToolError("invalid people.merge sources")
        selectors = [_person_selector(item, "sources") for item in sources]
        if len({identity(item) for item in selectors}) != len(selectors):
            raise ToolError("people.merge sources must differ")
        return {
            "target": _person_selector(arguments.get("target"), "target"),
            "sources": selectors,
        }
    if tool == "people.add":
        # Name + stated aliases only; the model can never name another
        # user, merge identities, or attach contact details. Bounds and
        # control-character rejection mirror the store so a proposal
        # that passes here cannot die at execution for shape reasons.
        if not set(arguments) <= {"name", "aliases"} or "name" not in arguments:
            raise ToolError("invalid people.add arguments")
        name = _string(arguments.get("name"), "name", 120)
        raw_aliases = arguments.get("aliases", [])
        if not isinstance(raw_aliases, list) or len(raw_aliases) > 20:
            raise ToolError("invalid tool field: aliases")
        aliases: list[str] = []
        seen = {identity(name)}
        for raw in raw_aliases:
            alias = _string(raw, "alias", 120)
            if identity(alias) not in seen:
                seen.add(identity(alias))
                aliases.append(alias)
        if any(ord(ch) < 32 for ch in name) or any(
                ord(ch) < 32 for alias in aliases for ch in alias):
            raise ToolError("invalid people.add name or alias")
        return {"name": name, "aliases": aliases}
    if tool == "goal.create":
        allowed = {"title", "description", "target_at"}
        if not set(arguments) <= allowed or "title" not in arguments:
            raise ToolError("invalid goal.create arguments")
        description = arguments.get("description", "")
        if not isinstance(description, str) or len(description) > 5000:
            raise ToolError("invalid tool field: description")
        target_at = arguments.get("target_at")
        if target_at is not None:
            if isinstance(target_at, bool) or not isinstance(
                target_at, (str, int, float)
            ):
                raise ToolError("invalid goal target_at")
            try:
                target_at = parse_datetime(target_at, now)
            except Exception as exc:
                raise ToolError("invalid goal target_at") from exc
            if not math.isfinite(target_at):
                raise ToolError("invalid goal target_at")
        return {
            "title": _string(arguments.get("title"), "title", 500),
            "description": description,
            "target_at": target_at,
        }
    if tool in {"goal.complete", "goal.archive", "goal.reopen"}:
        return _goal_selector(tool, arguments)
    if tool == "goal.delete":
        # Same discipline as task.delete: selector-only proposal,
        # review pins exact title/status, execution re-validates.
        if set(arguments) == {"goal_id", "expected_title",
                              "expected_status", "expected_progress",
                              "expected_history_count"}:
            status = arguments.get("expected_status")
            if status not in {"active", "completed", "archived"}:
                raise ToolError("invalid goal.delete expected_status")
            progress = arguments.get("expected_progress")
            if (isinstance(progress, bool)
                    or not isinstance(progress, int)
                    or not 0 <= progress <= 100):
                raise ToolError("invalid goal.delete expected_progress")
            history_count = arguments.get("expected_history_count")
            if (isinstance(history_count, bool)
                    or not isinstance(history_count, int)
                    or history_count < 0):
                raise ToolError(
                    "invalid goal.delete expected_history_count")
            return {
                "goal_id": _string(arguments.get("goal_id"), "goal_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 500),
                "expected_status": status,
                "expected_progress": progress,
                "expected_history_count": history_count,
            }
        return _goal_selector(tool, arguments)
    if tool == "longtask.delete":
        # Same discipline as task.delete/goal.delete: selector-only
        # proposal, review pins exact title/status, execution
        # re-validates so a long task that started/finished after
        # the card is not deleted in an unapproved state.
        if set(arguments) == {"longtask_id", "expected_title",
                              "expected_status"}:
            status = arguments.get("expected_status")
            if status not in {"pending", "running", "paused",
                              "interrupted", "completed", "cancelled"}:
                raise ToolError("invalid longtask.delete expected_status")
            return {
                "longtask_id": _string(
                    arguments.get("longtask_id"), "longtask_id", 180),
                "expected_title": _string(
                    arguments.get("expected_title"), "expected_title", 500),
                "expected_status": status,
            }
        return _longtask_selector(tool, arguments)
    if tool == "goal.undo":
        # Proposal form is one selector only: the model never names a
        # history row. Local review resolves the goal and pins the
        # exact history_id it would undo into the approval payload;
        # that normalized form is re-validated here at execution.
        if set(arguments) == {"goal_id", "history_id"}:
            return {
                "goal_id": _string(arguments.get("goal_id"), "goal_id", 180),
                "history_id": _integer(
                    arguments.get("history_id"), "history_id", 1, 10**18),
            }
        return _goal_selector(tool, arguments)
    if tool == "goal.progress":
        # Selector plus the exact percentage the user stated. 100 is
        # completion (goal.complete), never a progress value, so a
        # progress write cannot silently mark a goal done.
        if "progress" not in arguments:
            raise ToolError("goal.progress needs progress")
        selector = _goal_selector(
            tool, {k: v for k, v in arguments.items() if k != "progress"})
        return {**selector,
                "progress": _integer(arguments.get("progress"),
                                     "progress", 0, 99)}
    if tool == "goal.update":
        # Active-goal edit only: at least one of new_title/description/
        # target_at, never status/progress (their own tools). target_at
        # may be explicit null to clear a target the user removed.
        change_keys = {"new_title", "description", "target_at"}
        if not change_keys & set(arguments):
            raise ToolError("goal.update needs a change")
        selector = _goal_selector(
            tool, {k: v for k, v in arguments.items()
                   if k not in change_keys})
        result = dict(selector)
        if "new_title" in arguments:
            result["new_title"] = _string(
                arguments.get("new_title"), "new_title", 500)
        if "description" in arguments:
            description = arguments.get("description")
            if not isinstance(description, str) or len(description) > 5000:
                raise ToolError("invalid tool field: description")
            result["description"] = description
        if "target_at" in arguments:
            target_at = arguments.get("target_at")
            if target_at is not None:
                if isinstance(target_at, bool) or not isinstance(
                    target_at, (str, int, float)
                ):
                    raise ToolError("invalid goal target_at")
                try:
                    target_at = parse_datetime(target_at, now)
                except Exception as exc:
                    raise ToolError("invalid goal target_at") from exc
                if not math.isfinite(target_at):
                    raise ToolError("invalid goal target_at")
            result["target_at"] = target_at
        return result
    if tool in {"memory.correct", "memory.remember"}:
        # Only the key and the value: the model must never set
        # provenance/consent/confidence metadata for a memory write.
        if set(arguments) != {"key", "value"}:
            raise ToolError(f"{tool} needs only key and value")
        return {
            "key": _string(arguments.get("key"), "key", 120),
            "value": _string(arguments.get("value"), "value", 5000),
        }
    if tool == "followup.unsnooze":
        # Proposal form: query as the user stated it only; the model
        # must never set promise/occurrence ids or expected_*
        # metadata. Local review pins the exact snoozed
        # missed-promise prompt (incl. its snoozed_until) into the
        # approval payload; that pinned form is re-validated here.
        if set(arguments) == {"query", "promise_id", "expected_title",
                              "expected_due_at",
                              "expected_snoozed_until"}:
            result = {"query": _string(arguments.get("query"),
                                       "query", 200)}
            for field, limit in (("promise_id", 200),
                                 ("expected_title", 500)):
                result[field] = _string(arguments.get(field), field,
                                        limit)
            for field in ("expected_due_at",
                          "expected_snoozed_until"):
                value = arguments.get(field)
                if (isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(float(value))
                        or not 0 < float(value) < 4_102_444_800):
                    raise ToolError(
                        f"followup.unsnooze {field} is invalid")
                result[field] = float(value)
        elif set(arguments) == {"query"}:
            result = {"query": _string(arguments.get("query"),
                                       "query", 200)}
        else:
            raise ToolError("followup.unsnooze needs only query")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values() if isinstance(value, str)):
            raise ToolError(
                "followup.unsnooze fields must not contain "
                "control characters")
        return result
    if tool == "followup.snooze":
        # Proposal form: query as the user stated it plus minutes
        # from the established bounded options only; the model must
        # never set promise/occurrence ids or expected_* metadata.
        # Local review pins the exact visible missed-promise prompt
        # into the approval payload; that pinned form is
        # re-validated here at execution.
        minutes = arguments.get("minutes")
        if (isinstance(minutes, bool) or not isinstance(minutes, int)
                or minutes not in (5, 15, 30, 60)):
            raise ToolError(
                "followup.snooze minutes must be one of 5/15/30/60")
        if set(arguments) == {"query", "minutes", "promise_id",
                              "expected_title", "expected_due_at"}:
            due = arguments.get("expected_due_at")
            if (isinstance(due, bool)
                    or not isinstance(due, (int, float))
                    or not math.isfinite(float(due))
                    or not 0 < float(due) < 4_102_444_800):
                raise ToolError(
                    "followup.snooze expected_due_at is invalid")
            result = {
                "query": _string(arguments.get("query"), "query", 200),
                "minutes": minutes,
                "promise_id": _string(arguments.get("promise_id"),
                                      "promise_id", 200),
                "expected_title": _string(
                    arguments.get("expected_title"),
                    "expected_title", 500),
                "expected_due_at": float(due),
            }
        elif set(arguments) == {"query", "minutes"}:
            result = {"query": _string(arguments.get("query"),
                                       "query", 200),
                      "minutes": minutes}
        else:
            raise ToolError("followup.snooze needs only query+minutes")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values() if isinstance(value, str)):
            raise ToolError(
                "followup.snooze fields must not contain "
                "control characters")
        return result
    if tool == "followup.acknowledge":
        # Proposal form: one query as the user stated it only; the
        # model must never set promise/occurrence ids or expected_*
        # metadata. Local review pins the exact visible missed-promise
        # prompt into the approval payload; that pinned form is
        # re-validated here at execution.
        if set(arguments) == {"query", "promise_id", "expected_title",
                              "expected_due_at"}:
            due = arguments.get("expected_due_at")
            if (isinstance(due, bool)
                    or not isinstance(due, (int, float))
                    or not math.isfinite(float(due))
                    or not 0 < float(due) < 4_102_444_800):
                raise ToolError(
                    "followup.acknowledge expected_due_at is invalid")
            result = {
                "query": _string(arguments.get("query"), "query", 200),
                "promise_id": _string(arguments.get("promise_id"),
                                      "promise_id", 200),
                "expected_title": _string(
                    arguments.get("expected_title"),
                    "expected_title", 500),
                "expected_due_at": float(due),
            }
        elif set(arguments) == {"query"}:
            result = {"query": _string(arguments.get("query"),
                                       "query", 200)}
        else:
            raise ToolError("followup.acknowledge needs only query")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values() if isinstance(value, str)):
            raise ToolError(
                "followup.acknowledge fields must not contain "
                "control characters")
        return result
    if tool in {"followup.complete", "followup.reschedule",
                "followup.drop"}:
        # Proposal form: query as the user stated it only (plus, for
        # reschedule, the explicitly stated future new_due_at); the
        # model must never set promise/task/occurrence ids or
        # expected_* metadata. Local review pins the exact visible
        # missed promise into the approval payload; that pinned form
        # is re-validated here at execution.
        proposal = {"query"}
        if tool == "followup.reschedule":
            proposal = proposal | {"new_due_at"}
        pinned = proposal | {"promise_id", "expected_title",
                             "expected_due_at"}
        if set(arguments) == pinned:
            due = arguments.get("expected_due_at")
            if (isinstance(due, bool)
                    or not isinstance(due, (int, float))
                    or not math.isfinite(float(due))
                    or not 0 < float(due) < 4_102_444_800):
                raise ToolError(
                    f"{tool} expected_due_at is invalid")
            result = {
                "query": _string(arguments.get("query"), "query", 200),
                "promise_id": _string(arguments.get("promise_id"),
                                      "promise_id", 200),
                "expected_title": _string(
                    arguments.get("expected_title"),
                    "expected_title", 500),
                "expected_due_at": float(due),
            }
        elif set(arguments) == proposal:
            result = {"query": _string(arguments.get("query"),
                                       "query", 200)}
        else:
            raise ToolError(
                f"{tool} needs only query"
                + ("+new_due_at"
                   if tool == "followup.reschedule" else ""))
        if tool == "followup.reschedule":
            result["new_due_at"] = _epoch(
                arguments.get("new_due_at"), "new_due_at", now,
                future=True)
            if result.get("expected_due_at") == result["new_due_at"]:
                raise ToolError(
                    "followup.reschedule new_due_at is unchanged",
                    "no_change")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values() if isinstance(value, str)):
            raise ToolError(
                f"{tool} fields must not contain control characters")
        return result
    if tool == "promise.cancel":
        # Proposal form: category/title as the user stated them only;
        # the model must never set promise_id/status/confirm metadata.
        # Local review pins the exact pending promise into the approval
        # payload; that pinned form is re-validated here at execution.
        if set(arguments) == {"category", "title", "promise_id",
                              "expected_category", "expected_title"}:
            result = {
                "category": _string(arguments.get("category"),
                                    "category", 80),
                "title": _string(arguments.get("title"), "title", 500),
                "promise_id": _string(arguments.get("promise_id"),
                                      "promise_id", 64),
                "expected_category": _string(
                    arguments.get("expected_category"),
                    "expected_category", 80),
                "expected_title": _string(
                    arguments.get("expected_title"),
                    "expected_title", 500),
            }
        elif set(arguments) == {"category", "title"}:
            result = {
                "category": _string(arguments.get("category"),
                                    "category", 80),
                "title": _string(arguments.get("title"), "title", 500),
            }
        else:
            raise ToolError(
                "promise.cancel needs only category and title")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values()):
            raise ToolError(
                "promise.cancel fields must not contain "
                "control characters")
        return result
    if tool == "promise.complete":
        # Proposal form: category/title as the user stated them only;
        # the model must never set promise_id/status/confirm metadata.
        # Local review pins the exact pending promise into the approval
        # payload; that pinned form is re-validated here at execution.
        if set(arguments) == {"category", "title", "promise_id",
                              "expected_category", "expected_title"}:
            result = {
                "category": _string(arguments.get("category"),
                                    "category", 80),
                "title": _string(arguments.get("title"), "title", 500),
                "promise_id": _string(arguments.get("promise_id"),
                                      "promise_id", 64),
                "expected_category": _string(
                    arguments.get("expected_category"),
                    "expected_category", 80),
                "expected_title": _string(
                    arguments.get("expected_title"),
                    "expected_title", 500),
            }
        elif set(arguments) == {"category", "title"}:
            result = {
                "category": _string(arguments.get("category"),
                                    "category", 80),
                "title": _string(arguments.get("title"), "title", 500),
            }
        else:
            raise ToolError(
                "promise.complete needs only category and title")
        if any(any(ord(c) < 32 for c in value)
               for value in result.values()):
            raise ToolError(
                "promise.complete fields must not contain "
                "control characters")
        return result
    if tool == "promise.add":
        # Only category/title as the user stated them: the model must
        # never set consent/confirmed_at/status/id metadata -- the
        # approval card itself is the explicit consent to record.
        if set(arguments) != {"category", "title"}:
            raise ToolError("promise.add needs only category and title")
        result = {
            "category": _string(arguments.get("category"), "category", 80),
            "title": _string(arguments.get("title"), "title", 500),
        }
        if any(any(ord(c) < 32 for c in result[field])
               for field in ("category", "title")):
            raise ToolError(
                "promise.add fields must not contain control characters")
        return result
    if tool == "preference.delete":
        # Proposal form is category+key exactly as the user stated
        # them: no confirm flag or value from the model -- the
        # approval card is the confirmation. Local review pins the
        # currently stored value as expected_value, and that pinned
        # form is re-validated here at execution.
        if set(arguments) not in ({"category", "key"},
                                  {"category", "key", "expected_value"}):
            raise ToolError(
                "preference.delete needs only category and key")
        result = {
            "category": _string(arguments.get("category"), "category", 80),
            "key": _string(arguments.get("key"), "key", 120),
        }
        if any(any(ord(c) < 32 for c in result[field])
               for field in ("category", "key")):
            raise ToolError(
                "preference.delete fields must not contain control characters")
        if "expected_value" in arguments:
            expected = arguments["expected_value"]
            if not isinstance(expected, str) or not expected \
                    or len(expected) > 10_000:
                raise ToolError(
                    "preference.delete expected_value is invalid")
            result["expected_value"] = expected
        return result
    if tool == "preference.set":
        # Only category/key/value as the user stated them: the model
        # must never set consent/confirmed_at metadata -- the approval
        # card itself is the explicit consent to save.
        if set(arguments) not in (
                {"category", "key", "value"},
                {"category", "key", "value", "expected_existing_value"}):
            raise ToolError("preference.set needs only category, key and value")
        result = {
            "category": _string(arguments.get("category"), "category", 80),
            "key": _string(arguments.get("key"), "key", 120),
            "value": _string(arguments.get("value"), "value", 2000),
        }
        if any(any(ord(c) < 32 for c in result[field])
               for field in ("category", "key", "value")):
            raise ToolError("preference.set fields must not contain control characters")
        if "expected_existing_value" in arguments:
            # Pinned form added by local review: the value currently
            # stored (None when creating), so a stale card cannot
            # overwrite a newer value saved after the card was issued.
            pin = arguments["expected_existing_value"]
            if pin is not None and (not isinstance(pin, str)
                                    or len(pin) > 10_000 or "\x00" in pin):
                raise ToolError("invalid preference.set expected_existing_value")
            result["expected_existing_value"] = pin
        return result
    if tool == "memory.forget":
        # Only the exact key: no query/fuzzy deletion, no confirm flag
        # from the model -- the approval card is the confirmation.
        if set(arguments) != {"key"}:
            raise ToolError("memory.forget needs only key")
        return {"key": _string(arguments.get("key"), "key", 120)}
    if tool == "memory.undo":
        # Proposal form is the exact key only; local review pins the
        # correction history_id into the approval payload, and that
        # normalized form is re-validated here at execution.
        if set(arguments) == {"key", "history_id"}:
            return {
                "key": _string(arguments.get("key"), "key", 120),
                "history_id": _integer(
                    arguments.get("history_id"), "history_id", 1, 10**18),
            }
        if set(arguments) != {"key"}:
            raise ToolError("memory.undo needs only key")
        return {"key": _string(arguments.get("key"), "key", 120)}
    if tool == "memory.review.resolve":
        # Proposal form: exact key + kind + title as shown by
        # memory.review + the user's explicit decision; the model
        # never names a derivative/reference id. Local review pins
        # the exact derivative_id into the approval payload; that
        # normalized form is re-validated here at execution.
        if set(arguments) == {"key", "kind", "title", "decision",
                              "derivative_id"}:
            result = {
                "key": _string(arguments.get("key"), "key", 120),
                "kind": arguments.get("kind"),
                "title": _string(arguments.get("title"), "title", 500),
                "decision": arguments.get("decision"),
                "derivative_id": _string(
                    arguments.get("derivative_id"), "derivative_id", 180),
            }
        elif set(arguments) == {"key", "kind", "title", "decision"}:
            result = {
                "key": _string(arguments.get("key"), "key", 120),
                "kind": arguments.get("kind"),
                "title": _string(arguments.get("title"), "title", 500),
                "decision": arguments.get("decision"),
            }
        else:
            raise ToolError(
                "memory.review.resolve needs key, kind, title and "
                "decision only")
        if result["kind"] not in {"task", "notification", "brief"}:
            raise ToolError("invalid memory.review.resolve kind")
        if result["decision"] not in {"keep", "invalidate"}:
            raise ToolError("invalid memory.review.resolve decision")
        return result
    if tool == "notification.snooze":
        # Minutes must be one bounded option the user stated; any other
        # duration is rejected, never rounded into an invented schedule.
        if "minutes" not in arguments:
            raise ToolError("notification.snooze needs minutes")
        selector = _notification_selector(
            tool, {k: v for k, v in arguments.items() if k != "minutes"})
        minutes = arguments.get("minutes")
        if not isinstance(minutes, int) or isinstance(minutes, bool) \
                or minutes not in SNOOZE_OPTIONS:
            raise ToolError("notification.snooze minutes must be 5, 15, 30 or 60")
        return {**selector, "minutes": minutes}
    if tool in {"notification.read", "notification.unsnooze",
                "notification.unread"}:
        return _notification_selector(tool, arguments)
    if tool == "longtask.create":
        # Exactly a title and the step texts the user stated: 1-20
        # bounded steps, mirroring the store limits so an approved
        # card can always execute. No status/id/tool attachments from
        # the model -- creation is pending-only and runs nothing.
        if set(arguments) != {"title", "steps"}:
            raise ToolError("longtask.create needs only title and steps")
        steps = arguments.get("steps")
        if not isinstance(steps, list) or not 1 <= len(steps) <= 20:
            raise ToolError("longtask.create needs 1 to 20 steps")
        return {
            "title": _string(arguments.get("title"), "title", 200),
            "steps": [_string(step, "step", 200) for step in steps],
        }
    if tool == "longtask.rename":
        # Selector names the not-completed/cancelled long task;
        # new_title is the stated replacement (mirrors task.rename).
        if "new_title" not in arguments:
            raise ToolError("longtask.rename needs new_title")
        selector = _longtask_selector(
            tool, {k: v for k, v in arguments.items()
                   if k != "new_title"})
        return {**selector, "new_title": _string(
            arguments.get("new_title"), "new_title", 200)}
    if tool == "longtask.step_add":
        # Proposal form: one selector + the stated step text; the
        # model never names a count. Local review resolves the task
        # and pins longtask_id + step + expected_total_steps into
        # the approval payload; that pinned form is re-validated
        # here at execution.
        if set(arguments) == {"longtask_id", "step",
                              "expected_total_steps"}:
            return {
                "longtask_id": _string(
                    arguments.get("longtask_id"), "longtask_id", 180),
                "step": _string(arguments.get("step"), "step", 200),
                "expected_total_steps": _integer(
                    arguments.get("expected_total_steps"),
                    "expected_total_steps", 1, 19),
            }
        if "step" not in arguments:
            raise ToolError("longtask.step_add needs step")
        selector = _longtask_selector(
            tool, {k: v for k, v in arguments.items() if k != "step"})
        return {**selector, "step": _string(
            arguments.get("step"), "step", 200)}
    if tool == "longtask.step_remove":
        # Proposal form: one selector + the stated step text; the
        # model never names an index or count. Local review resolves
        # exactly one not-yet-run matching step and pins longtask_id
        # + step_index + step + expected_total_steps; that pinned
        # form is re-validated here at execution.
        if set(arguments) == {"longtask_id", "step_index", "step",
                              "expected_total_steps"}:
            return {
                "longtask_id": _string(
                    arguments.get("longtask_id"), "longtask_id", 180),
                "step_index": _integer(
                    arguments.get("step_index"), "step_index", 0, 19),
                "step": _string(arguments.get("step"), "step", 200),
                "expected_total_steps": _integer(
                    arguments.get("expected_total_steps"),
                    "expected_total_steps", 2, 20),
            }
        if "step" not in arguments:
            raise ToolError("longtask.step_remove needs step")
        selector = _longtask_selector(
            tool, {k: v for k, v in arguments.items() if k != "step"})
        return {**selector, "step": _string(
            arguments.get("step"), "step", 200)}
    if tool in {"longtask.pause", "longtask.resume", "longtask.cancel"}:
        return _longtask_selector(tool, arguments)
    if tool == "longtask.undo":
        # Proposal form is one selector only: the model never names a
        # history row. Local review resolves the long task and pins
        # the exact history_id it would undo into the approval
        # payload; that normalized form is re-validated here.
        if set(arguments) == {"longtask_id", "history_id"}:
            return {
                "longtask_id": _string(
                    arguments.get("longtask_id"), "longtask_id", 180),
                "history_id": _integer(
                    arguments.get("history_id"), "history_id", 1, 10**18),
            }
        return _longtask_selector(tool, arguments)
    if tool == "longtask.advance":
        # Proposal form is one selector only: the model never names a
        # step. Local review resolves the running task and pins its
        # exact current step_index into the approval payload; that
        # normalized form is re-validated here at execution.
        if set(arguments) == {"longtask_id", "step_index"}:
            return {
                "longtask_id": _string(
                    arguments.get("longtask_id"), "longtask_id", 180),
                "step_index": _integer(
                    arguments.get("step_index"), "step_index", 0, 20),
            }
        return _longtask_selector(tool, arguments)
    if tool == "longtask.attach":
        # Proposal form: one selector + attach_tool (an allowlisted
        # read-only tool name) + optional attach_arguments and an
        # optional step_index the user stated; omitted step means the
        # task's current step, pinned by local review. The nested
        # arguments are normalized by the same validator the attached
        # tool itself uses, so an approved card can always execute
        # and a write/external tool can never be attached.
        keys = set(arguments)
        selectors = keys & {"longtask_id", "title", "query"}
        if len(selectors) != 1 or not keys <= selectors | {
                "attach_tool", "attach_arguments", "step_index"}:
            raise ToolError(
                "longtask.attach needs one selector, attach_tool and "
                "optional attach_arguments/step_index only")
        attach_tool = arguments.get("attach_tool")
        if attach_tool not in READ_ONLY_TOOLS:
            raise ToolError(
                "longtask.attach attach_tool must be a read-only local tool",
                "approval_required")
        attach_arguments = arguments.get("attach_arguments", {})
        if not isinstance(attach_arguments, dict):
            raise ToolError("longtask.attach attach_arguments must be an object")
        _tool, normalized_arguments = normalize_tool_call(
            attach_tool, attach_arguments, now)
        result = _longtask_selector(
            tool, {k: arguments[k] for k in selectors})
        result["attach_tool"] = attach_tool
        result["attach_arguments"] = normalized_arguments
        if "step_index" in arguments:
            result["step_index"] = _integer(
                arguments.get("step_index"), "step_index", 0, 19)
        return result
    if tool == "brief.outbox.clear":
        # Proposal form is empty: the model never names a count.
        # Local review pins the exact current ledger size into the
        # approval payload; that normalized form is re-validated
        # here at execution.
        if set(arguments) == {"expected_count"}:
            return {"expected_count": _integer(
                arguments.get("expected_count"), "expected_count",
                1, 100000)}
        if arguments:
            raise ToolError("brief.outbox.clear needs no arguments")
        return {}
    if tool == "people.update":
        # Proposal: person selector as the user named them plus at
        # least one of new_name/aliases (aliases replaces the whole
        # set; [] clears it).  Pinned form from local review:
        # person_id + expected_name/expected_aliases + the change.
        # The model never supplies expected_* or another user.
        change_keys = {"new_name", "aliases"}
        if not change_keys & set(arguments):
            raise ToolError("people.update needs a change")
        result: dict[str, Any] = {}
        if "person_id" in arguments or "expected_name" in arguments:
            if set(arguments) - change_keys != {
                    "person_id", "expected_name", "expected_aliases"}:
                raise ToolError("invalid people.update arguments")
            result["person_id"] = _string(
                arguments.get("person_id"), "person_id", 180)
            result["expected_name"] = _person_text(
                arguments.get("expected_name"), "expected_name")
            result["expected_aliases"] = _person_aliases(
                arguments.get("expected_aliases"), "expected_aliases")
        else:
            if set(arguments) - change_keys != {"person"}:
                raise ToolError("invalid people.update arguments")
            result["person"] = _person_text(
                arguments.get("person"), "person")
        if "new_name" in arguments:
            result["new_name"] = _person_text(
                arguments.get("new_name"), "new_name")
        if "aliases" in arguments:
            result["aliases"] = _person_aliases(
                arguments.get("aliases"), "aliases")
        return result
    if tool == "notification.read_all":
        # Proposal form is empty: the model never names a count.
        # Local review pins the exact current unread count into the
        # approval payload; that normalized form is re-validated
        # here at execution. Snoozed rows are never touched.
        if set(arguments) == {"expected_count"}:
            return {"expected_count": _integer(
                arguments.get("expected_count"), "expected_count",
                1, 100000)}
        if arguments:
            raise ToolError("notification.read_all needs no arguments")
        return {}
    if tool == "file.retention.set":
        # Proposal: one owned-file selector + the user's explicit
        # retain choice (+ optional bounded days when enabling).
        # The model never supplies confirm or the current state;
        # local review pins file_id + expected state into the
        # approval payload, and that pinned form is re-validated
        # here at execution.
        keys = set(arguments)
        if keys == {"file_id", "retain", "retention_seconds",
                    "expected_retain", "expected_expires_at"}:
            retain = arguments.get("retain")
            expected = arguments.get("expected_retain")
            if not isinstance(retain, bool) \
                    or not isinstance(expected, bool):
                raise ToolError("invalid file.retention.set arguments")
            seconds = arguments.get("retention_seconds")
            if retain:
                seconds = _integer(seconds, "retention_seconds",
                                   1, 365 * 24 * 60 * 60)
            elif seconds is not None:
                raise ToolError("invalid file.retention.set arguments")
            expires = arguments.get("expected_expires_at")
            if expected:
                if isinstance(expires, bool) or not isinstance(
                        expires, (int, float)):
                    raise ToolError("invalid file.retention.set arguments")
                expires = float(expires)
            elif expires is not None:
                raise ToolError("invalid file.retention.set arguments")
            return {
                "file_id": _string(arguments.get("file_id"),
                                   "file_id", 180),
                "retain": retain, "retention_seconds": seconds,
                "expected_retain": expected,
                "expected_expires_at": expires,
            }
        if not keys <= {"file_id", "name", "query", "retain",
                        "retention_days"} or "retain" not in keys:
            raise ToolError("invalid file.retention.set arguments")
        retain = arguments.get("retain")
        if not isinstance(retain, bool):
            raise ToolError("invalid file.retention.set arguments")
        selector = _file_selector(tool, {
            k: v for k, v in arguments.items()
            if k not in {"retain", "retention_days"}})
        if retain:
            days = _integer(arguments.get("retention_days", 7),
                            "retention_days", 1, 365)
            seconds = days * 24 * 60 * 60
        elif "retention_days" in arguments:
            raise ToolError("invalid file.retention.set arguments")
        else:
            seconds = None
        return {**selector, "retain": retain,
                "retention_seconds": seconds}
    if tool == "conversation.clear":
        # Proposal form is empty: the model never names a count.
        # Local review pins the exact stored-turn count into the
        # approval payload; that normalized form is re-validated
        # here at execution. Preferences are never touched.
        if set(arguments) == {"expected_count"}:
            return {"expected_count": _integer(
                arguments.get("expected_count"), "expected_count",
                1, 100000)}
        if arguments:
            raise ToolError("conversation.clear needs no arguments")
        return {}
    raise ToolError("unknown local tool", "unknown_tool")


def resolve_deletable_person(store: Store, user_id: str,
                             selector: str) -> dict[str, Any]:
    """Exactly one owned person by exact name/alias/id, fail closed."""
    matches = [
        row for row in store.list_people(user_id)
        if isinstance(row, dict) and (
            row.get("id") == selector
            or identity(str(row.get("name") or "")) == identity(selector)
            or any(identity(str(a)) == identity(selector)
                   for a in (row.get("aliases") or [])))
    ]
    if not matches:
        raise ToolError("person not found for this user", "not_found")
    if len(matches) > 1:
        raise ToolError("person selector is ambiguous", "ambiguous")
    return matches[0]


def _person_selector(value: Any, key: str = "person") -> str:
    selector = _string(value, key, 180)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in selector):
        raise ToolError(f"invalid tool field: {key}")
    return selector


def _pinned_person(value: Any, key: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {
            "person_id", "expected_name", "expected_aliases"}:
        raise ToolError("invalid people.merge pinned person")
    aliases = value.get("expected_aliases")
    if not isinstance(aliases, list) or len(aliases) > MAX_ALIASES_PER_PERSON:
        raise ToolError("invalid people.merge expected_aliases")
    clean = [_person_selector(alias, "expected_aliases") for alias in aliases]
    if len({identity(alias) for alias in clean}) != len(clean):
        raise ToolError("invalid people.merge expected_aliases")
    return {
        "person_id": _person_selector(value.get("person_id"), "person_id"),
        "expected_name": _person_selector(
            value.get("expected_name"), "expected_name"),
        "expected_aliases": clean,
    }


def _resolve_person(rows: list[dict[str, Any]], selector: str) -> dict[str, Any]:
    matches = [
        row for row in rows
        if row.get("id") == selector
        or identity(str(row.get("name") or "")) == identity(selector)
        or any(identity(str(alias)) == identity(selector)
               for alias in (row.get("aliases") or []))
    ]
    if not matches:
        raise ToolError("person not found for this user", "not_found")
    if len(matches) > 1:
        raise ToolError("person selector is ambiguous", "ambiguous")
    return matches[0]


def resolve_people_merge(
        store: Store, user_id: str,
        arguments: dict[str, Any]) -> dict[str, Any]:
    """Resolve a people.merge proposal to its pinned approval form.

    Owner-scoped exact name/alias/id matching only; missing or
    ambiguous selectors, the target among the sources, duplicate
    sources, and a merged alias set over the per-person cap all fail
    closed before any approval card is issued.
    """
    rows = [row for row in store.list_people(user_id)
            if isinstance(row, dict)]
    target = _resolve_person(rows, arguments["target"])
    sources = [_resolve_person(rows, selector)
               for selector in arguments["sources"]]
    source_ids = [row["id"] for row in sources]
    if target["id"] in source_ids or len(set(source_ids)) != len(source_ids):
        raise ToolError("people.merge target and sources must differ")
    merged_identities = {identity(target["name"])}
    merged_identities.update(
        identity(alias) for alias in (target.get("aliases") or []))
    for row in sources:
        merged_identities.add(identity(row["name"]))
        merged_identities.update(
            identity(alias) for alias in (row.get("aliases") or []))
    if len(merged_identities) - 1 > MAX_ALIASES_PER_PERSON:
        raise ToolError(
            "merged person would exceed the alias limit", "alias_limit")

    def pin(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "person_id": row["id"],
            "expected_name": row["name"],
            "expected_aliases": sorted(row.get("aliases") or []),
        }

    return {"target": pin(target), "sources": [pin(row) for row in sources]}


def normalize_tool_call(tool: Any, arguments: Any, now: float) -> tuple[str, dict[str, Any]]:
    if not isinstance(tool, str) or tool not in TOOL_DEFINITIONS:
        raise ToolError("unknown local tool", "unknown_tool")
    return tool, _arguments(tool, arguments, now)


def tool_catalog() -> list[dict[str, Any]]:
    return [
        {"id": key, **value, "live": False, "external_action": False}
        for key, value in TOOL_DEFINITIONS.items()
    ]


OPEN_TASK_STATUSES = {"pending", "fired"}
FINISHED_TASK_STATUSES = {"done", "cancelled"}


def _person_text(value: Any, key: str) -> str:
    if (not isinstance(value, str) or not value.strip()
            or len(value.strip()) > 120
            or any(ord(c) < 32 for c in value.strip())):
        raise ToolError(f"invalid tool field: {key}")
    return value.strip()


def _person_aliases(value: Any, key: str) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_ALIASES_PER_PERSON:
        raise ToolError(f"invalid tool field: {key}")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        alias = _person_text(raw, key)
        ident = identity(alias)
        if ident not in seen:
            seen.add(ident)
            result.append(alias)
    return result


def resolve_updatable_person(store: Store, user_id: str,
                             selector: str) -> dict[str, Any]:
    """Exactly one owned person by exact name/alias or known id."""
    wanted = identity(selector)
    matches = [
        row for row in store.list_people(user_id)
        if row.get("id") == selector
        or identity(str(row.get("name", ""))) == wanted
        or any(identity(str(a)) == wanted
               for a in row.get("aliases") or [])
    ]
    if len(matches) != 1:
        raise ToolError(
            f"people.update selector matched {len(matches)} people",
            "ambiguous_person" if matches else "not_found")
    return matches[0]


def _resolve_task(store: Store, user_id: str, selector: dict[str, Any],
                  statuses: set[str], label: str) -> dict[str, Any]:
    """Resolve a selector to exactly one owned task in ``statuses``.

    Missing, foreign, wrong-status, or ambiguous (zero or several title
    matches) selectors raise instead of guessing, so an approval card
    can never point at the wrong task.
    """
    task_id = selector.get("task_id")
    if task_id:
        row = store.get_task(user_id, task_id)
        if row is None:
            raise ToolError("task not found for this user", "not_found")
        if row.get("status") not in statuses:
            raise ToolError(f"task is not {label}", "not_open")
        return row
    wanted = normalise_text(selector.get("title") or selector.get("query") or "")
    if not wanted:
        raise ToolError("task selector is empty")
    rows = [
        row for row in store.list_tasks(user_id)
        if row.get("status") in statuses
    ]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"task selector matched {len(matches)} {label} tasks",
            "ambiguous_task" if matches else "not_found",
        )
    return matches[0]


def resolve_cancellable_approval(store: Store, user_id: str,
                                 selector: dict[str, Any],
                                 now: float) -> dict[str, Any]:
    """Exactly one cancellable unexpired owned approval, fail closed.

    Cancellable means pending, or approved but not yet executed: an
    approval given by mistake must still be cancellable. A query
    resolves only among cancellable cards, so an old used or rejected
    card with the same action never makes the live one ambiguous; an
    id must itself be cancellable and unexpired.
    """
    def cancellable(row: dict[str, Any]) -> bool:
        return row.get("status") in {"pending", "approved"} \
            and (row.get("expires_at") or 0) > now
    approval_id = selector.get("approval_id")
    if approval_id:
        row = store.get_approval(user_id, approval_id)
        if row is None:
            raise ToolError("approval not found for this user", "not_found")
        if not cancellable(row):
            raise ToolError(
                "approval is not cancellable and unexpired", "invalid_state")
        return row
    wanted = normalise_text(selector.get("query") or "")
    if not wanted:
        raise ToolError("approval selector is empty")
    rows = [r for r in store.list_approvals(user_id) if cancellable(r)]
    exact = [r for r in rows
             if normalise_text(r.get("action", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("action", ""))]
    if len(matches) != 1:
        raise ToolError(
            f"approval selector matched {len(matches)} cancellable approvals",
            "ambiguous_approval" if matches else "not_found",
        )
    return matches[0]


def _resolve_calendar_event(store: Store, user_id: str,
                            selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned calendar event, any status.

    Missing, foreign, or ambiguous (zero or several title matches)
    selectors raise instead of guessing.
    """
    event_id = selector.get("event_id")
    if event_id:
        row = store.get_calendar_event(user_id, event_id)
        if row is None:
            raise ToolError("calendar event not found for this user",
                            "not_found")
        return row
    wanted = normalise_text(selector.get("title")
                            or selector.get("query") or "")
    if not wanted:
        raise ToolError("calendar selector is empty")
    try:
        rows = store.owned_calendar_events(user_id)
    except CalendarError as exc:
        # A truncated owner scan cannot prove a title unique; fail
        # closed instead of guessing. Exact-id reads stay available.
        raise ToolError(
            "calendar title cannot be resolved safely for this user; "
            "name the event by its exact id",
            "ambiguous_event",
        ) from exc
    exact = [r for r in rows
             if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"calendar selector matched {len(matches)} owned events",
            "ambiguous_event" if matches else "not_found",
        )
    return matches[0]


def resolve_open_task(store: Store, user_id: str,
                      selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one open owned task (complete/reschedule/cancel/rename)."""
    return _resolve_task(store, user_id, selector, OPEN_TASK_STATUSES, "open")


def resolve_reopenable_task(store: Store, user_id: str,
                            selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one done/cancelled owned task (reopen), fail closed."""
    return _resolve_task(
        store, user_id, selector, FINISHED_TASK_STATUSES, "done or cancelled")


ALL_TASK_STATUSES = OPEN_TASK_STATUSES | FINISHED_TASK_STATUSES


def resolve_updatable_calendar_event(
        store: Store, user_id: str, selector: dict[str, Any],
        now: float) -> dict[str, Any]:
    """Exactly one owned confirmed event that has not ended yet.

    Missing, foreign, already-cancelled, already-ended, or ambiguous
    (zero or several title matches) selectors raise instead of
    guessing, so an approval card can never point at the wrong event.
    """
    event_id = selector.get("event_id")
    if event_id:
        row = store.get_calendar_event(user_id, event_id)
        if row is None:
            raise ToolError("calendar event not found for this user",
                            "not_found")
        if row.get("status") != "confirmed" or row.get("end_at", 0) <= now:
            raise ToolError("calendar event is not updatable",
                            "not_updatable")
        return row
    wanted = normalise_text(selector.get("title")
                            or selector.get("query") or "")
    if not wanted:
        raise ToolError("calendar selector is empty")
    rows = [
        row for row in store.list_calendar_events(
            user_id, start_at=0, end_at=4102444800, now=now)["items"]
        if row.get("end_at", 0) > now
    ]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"calendar selector matched {len(matches)} updatable events",
            "ambiguous_event" if matches else "not_found",
        )
    return matches[0]


def resolve_reschedulable_calendar_event(
        store: Store, user_id: str, selector: dict[str, Any],
        now: float) -> dict[str, Any]:
    """Exactly one owned confirmed event that has not ended yet.

    Missing, foreign, already-cancelled, already-ended, or ambiguous
    (zero or several title matches) selectors raise instead of
    guessing, so an approval card can never point at the wrong event.
    """
    event_id = selector.get("event_id")
    if event_id:
        row = store.get_calendar_event(user_id, event_id)
        if row is None:
            raise ToolError("calendar event not found for this user",
                            "not_found")
        if row.get("status") != "confirmed" or row.get("end_at", 0) <= now:
            raise ToolError("calendar event is not reschedulable",
                            "not_reschedulable")
        return row
    wanted = normalise_text(selector.get("title")
                            or selector.get("query") or "")
    if not wanted:
        raise ToolError("calendar selector is empty")
    rows = [
        row for row in store.list_calendar_events(
            user_id, start_at=0, end_at=4102444800, now=now)["items"]
        if row.get("end_at", 0) > now
    ]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"calendar selector matched {len(matches)} reschedulable events",
            "ambiguous_event" if matches else "not_found",
        )
    return matches[0]


def resolve_cancellable_calendar_event(
        store: Store, user_id: str, selector: dict[str, Any],
        now: float) -> dict[str, Any]:
    """Exactly one owned confirmed event that has not ended yet.

    Missing, foreign, already-cancelled, already-ended, or ambiguous
    (zero or several title matches) selectors raise instead of
    guessing, so an approval card can never point at the wrong event.
    """
    event_id = selector.get("event_id")
    if event_id:
        row = store.get_calendar_event(user_id, event_id)
        if row is None:
            raise ToolError("calendar event not found for this user",
                            "not_found")
        if row.get("status") != "confirmed" or row.get("end_at", 0) <= now:
            raise ToolError("calendar event is not cancellable",
                            "not_cancellable")
        return row
    wanted = normalise_text(selector.get("title")
                            or selector.get("query") or "")
    if not wanted:
        raise ToolError("calendar selector is empty")
    rows = [
        row for row in store.list_calendar_events(
            user_id, start_at=0, end_at=4102444800, now=now)["items"]
        if row.get("end_at", 0) > now
    ]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"calendar selector matched {len(matches)} cancellable events",
            "ambiguous_event" if matches else "not_found",
        )
    return matches[0]


def resolve_deletable_task(store: Store, user_id: str,
                           selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned task in any status (delete), fail closed."""
    return _resolve_task(store, user_id, selector, ALL_TASK_STATUSES,
                         "owned")


def resolve_undoable_task(store: Store, user_id: str,
                          selector: dict[str, Any]) -> dict[str, Any]:
    """One owned task (any status) with a pinned undoable change.

    Returns {"task": row, "undo": peek} where peek pins the exact
    history_id/action review saw. No undoable change -- including a
    task whose latest change is its creation, whose undo would
    delete it -- raises instead of making a destructive card.
    """
    row = _resolve_task(store, user_id, selector, ALL_TASK_STATUSES, "owned")
    peek = store.peek_task_undo(user_id, row["id"])
    if peek is None:
        raise ToolError("task has no undoable change", "no_undo")
    return {"task": row, "undo": peek}


def resolve_undoable_goal(store: Store, user_id: str,
                          selector: dict[str, Any]) -> dict[str, Any]:
    """One owned goal (any status) with a pinned undoable change.

    Returns {"goal": row, "undo": peek} where peek pins the exact
    history_id/action review saw. No undoable change -- including a
    goal whose latest change is its creation, whose undo would
    delete it -- raises instead of making a destructive card.
    """
    row = _resolve_goal(
        store, user_id, selector,
        {"active", "completed", "archived"}, "owned")
    peek = store.peek_goal_undo(user_id, row["id"])
    if peek is None:
        raise ToolError("goal has no undoable change", "no_undo")
    return {"goal": row, "undo": peek}


def resolve_undoable_memory(store: Store, user_id: str,
                            key: str) -> dict[str, Any]:
    """Pinned undoable correction for an exact owned key, fail closed."""
    peek = store.peek_memory_undo(user_id, key)
    if peek is None:
        raise ToolError("memory has no undoable correction", "no_undo")
    return peek


def _resolve_goal(store: Store, user_id: str, selector: dict[str, Any],
                  statuses: set[str], label: str) -> dict[str, Any]:
    """Resolve a selector to exactly one owned goal in ``statuses``.

    Missing, foreign, wrong-status, or ambiguous (zero or several title
    matches) selectors raise instead of guessing, so an approval card
    can never point at the wrong goal or repeat a finished transition.
    """
    goal_id = selector.get("goal_id")
    if goal_id:
        row = store.get_goal(user_id, goal_id)
        if row is None:
            raise ToolError("goal not found for this user", "not_found")
        if row.get("status") not in statuses:
            raise ToolError(f"goal is not {label}", "not_active")
        return row
    wanted = normalise_text(selector.get("title") or selector.get("query") or "")
    if not wanted:
        raise ToolError("goal selector is empty")
    rows = [
        row for row in store.list_goals(user_id)
        if row.get("status") in statuses
    ]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))
    ]
    if len(matches) != 1:
        raise ToolError(
            f"goal selector matched {len(matches)} {label} goals",
            "ambiguous_goal" if matches else "not_found",
        )
    return matches[0]


OPEN_OCCURRENCE_STATUSES = {"pending", "fired"}


def resolve_occurrence_target(store: Store, user_id: str,
                              args: dict[str, Any]) -> dict[str, Any]:
    """Pin one unresolved occurrence of one owned recurring series.

    The target is the occurrence at the exact ``occurrence_due_at`` the
    user stated, or -- when unstated -- the series' current occurrence
    (the one at the task's own due_at). A pinned ``occurrence_key``
    must still match that exact due time and status, so a stale card
    (occurrence resolved, moved, or series ended after review) fails
    closed instead of mutating a different occurrence. One-time tasks
    are rejected: their lifecycle is task.complete/reminder.cancel.
    """
    row = _resolve_task(store, user_id, args, ALL_TASK_STATUSES, "owned")
    if row.get("recurrence") in {None, "", "none"}:
        raise ToolError("task is not a recurring series", "not_recurring")
    occurrences = store.list_task_occurrences(user_id, row["id"])
    if "occurrence_key" in args:
        matches = [
            o for o in occurrences
            if o.get("occurrence_key") == args["occurrence_key"]
            and float(o.get("due_at")) == float(args["due_at"])
            and o.get("status") in OPEN_OCCURRENCE_STATUSES
        ]
    else:
        wanted_due = float(args.get("occurrence_due_at", row["due_at"]))
        matches = [
            o for o in occurrences
            if float(o.get("due_at")) == wanted_due
            and o.get("status") in OPEN_OCCURRENCE_STATUSES
        ]
    if len(matches) != 1:
        raise ToolError(
            f"occurrence selector matched {len(matches)} open occurrences",
            "ambiguous_occurrence" if matches else "not_found",
        )
    occurrence = matches[0]
    if "new_due_at" in args:
        if float(args["new_due_at"]) == float(occurrence["due_at"]):
            raise ToolError(
                "occurrence.reschedule new_due_at is unchanged", "no_change")
        if any(
            o.get("occurrence_key") != occurrence.get("occurrence_key")
            and float(o.get("due_at")) == float(args["new_due_at"])
            for o in occurrences
        ):
            raise ToolError(
                "another occurrence already uses this date", "invalid_state")
    return {"task": row, "occurrence": occurrence}


def resolve_active_goal(store: Store, user_id: str,
                        selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one active owned goal (complete/progress), fail closed."""
    return _resolve_goal(store, user_id, selector, {"active"}, "active")


def resolve_deletable_goal(store: Store, user_id: str,
                           selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned goal in any status (delete), fail closed."""
    return _resolve_goal(
        store, user_id, selector,
        {"active", "completed", "archived"}, "owned")


def resolve_archivable_goal(store: Store, user_id: str,
                            selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one active/completed owned goal (archive), fail closed."""
    return _resolve_goal(
        store, user_id, selector, {"active", "completed"},
        "active or completed")


def resolve_reopenable_goal(store: Store, user_id: str,
                            selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one completed/archived owned goal (reopen), fail closed."""
    return _resolve_goal(
        store, user_id, selector, {"completed", "archived"},
        "completed or archived")


def _resolve_notification(store: Store, user_id: str,
                          selector: dict[str, Any], statuses: set[str],
                          label: str) -> dict[str, Any]:
    """Exactly one owned notification in ``statuses``, fail closed."""
    notification_id = selector.get("notification_id")
    if notification_id:
        row = store.get_notification(user_id, notification_id)
        if row is None:
            raise ToolError("notification not found for this user", "not_found")
        if row.get("status") not in statuses:
            raise ToolError(f"notification is not {label}", "not_unread")
        return row
    wanted = normalise_text(selector.get("title") or selector.get("query") or "")
    if not wanted:
        raise ToolError("notification selector is empty")
    rows = [r for r in store.list_notifications(user_id)
            if r.get("status") in statuses]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))]
    if len(matches) != 1:
        raise ToolError(
            f"notification selector matched {len(matches)} {label} notifications",
            "ambiguous_notification" if matches else "not_found",
        )
    return matches[0]


def resolve_snoozable_notification(store: Store, user_id: str,
                                   selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one unread/snoozed owned notification (snooze)."""
    return _resolve_notification(
        store, user_id, selector, {"unread", "snoozed"}, "unread or snoozed")


def resolve_unread_notification(store: Store, user_id: str,
                                selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one unread owned notification (read), fail closed."""
    return _resolve_notification(store, user_id, selector, {"unread"}, "unread")


def resolve_snoozed_notification(store: Store, user_id: str,
                                 selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one snoozed owned notification (unsnooze), fail closed."""
    return _resolve_notification(
        store, user_id, selector, {"snoozed"}, "snoozed")


def resolve_read_notification(store: Store, user_id: str,
                              selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one read owned notification (unread), fail closed."""
    return _resolve_notification(
        store, user_id, selector, {"read"}, "read")


def _resolve_longtask(store: Store, user_id: str,
                      selector: dict[str, Any], statuses: set[str],
                      label: str) -> dict[str, Any]:
    """Exactly one owned long task in ``statuses``, fail closed."""
    longtask_id = selector.get("longtask_id")
    if longtask_id:
        row = store.get_long_task(user_id, longtask_id)
        if row is None:
            raise ToolError("long task not found for this user", "not_found")
        if row.get("status") not in statuses:
            raise ToolError(f"long task is not {label}", "invalid_state")
        return row
    wanted = normalise_text(selector.get("title") or selector.get("query") or "")
    if not wanted:
        raise ToolError("long task selector is empty")
    rows = [r for r in store.list_long_tasks(user_id)
            if r.get("status") in statuses]
    exact = [r for r in rows if normalise_text(r.get("title", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("title", ""))]
    if len(matches) != 1:
        raise ToolError(
            f"long task selector matched {len(matches)} {label} long tasks",
            "ambiguous_longtask" if matches else "not_found",
        )
    return matches[0]


def resolve_pausable_longtask(store: Store, user_id: str,
                              selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one running owned long task (pause), fail closed."""
    return _resolve_longtask(store, user_id, selector, {"running"}, "running")


def resolve_resumable_longtask(store: Store, user_id: str,
                               selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one pending/paused/interrupted owned long task (resume)."""
    return _resolve_longtask(
        store, user_id, selector,
        {"pending", "paused", "interrupted"},
        "pending, paused or interrupted")


def resolve_cancellable_longtask(store: Store, user_id: str,
                                 selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one not-completed/cancelled owned long task (cancel)."""
    return _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted"},
        "cancellable")


def resolve_renameable_longtask(store: Store, user_id: str,
                                selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one not-completed/cancelled owned long task (rename)."""
    return _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted"},
        "renameable")


def resolve_step_addable_longtask(store: Store, user_id: str,
                                  selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one not-completed/cancelled owned long task with room.

    A task already at the 20-step cap fails here so review never
    makes a dead card.
    """
    row = _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted"},
        "step-addable")
    steps = row.get("steps")
    total = len(steps) if isinstance(steps, list) \
        else int(row.get("total_steps", 0))
    if total >= 20:
        raise ToolError(
            "longtask.step_add task already has 20 steps",
            "invalid_state")
    return row


def resolve_step_removable_longtask(
        store: Store, user_id: str, selector: dict[str, Any],
        step: str) -> tuple[dict[str, Any], int]:
    """(row, step_index) for exactly one removable step.

    The stated step text must match exactly one not-yet-run step
    (index >= current_step) of a not-completed/cancelled owned long
    task with at least two steps; a completed, missing, or
    duplicated match fails closed so review never makes a dead or
    ambiguous card. A step carrying an attached tool is also
    rejected here (the store re-checks under its lock at
    execution), so review never cards a removal that cannot run.
    """
    row = _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted"},
        "step-removable")
    steps = row.get("steps")
    if not isinstance(steps, list) or len(steps) <= 1:
        raise ToolError(
            "longtask.step_remove task keeps at least one step",
            "invalid_state")
    current = int(row.get("current_step", 0))
    matches = [i for i in range(current, len(steps))
               if steps[i] == step]
    if len(matches) != 1:
        raise ToolError(
            "longtask.step_remove step is missing, already run, "
            "or ambiguous", "invalid_state")
    list_tools = getattr(store, "list_long_task_tools", None)
    if callable(list_tools):
        attached = list_tools(user_id, row["id"]) or []
        if any(isinstance(tool, dict)
               and tool.get("step_index") == matches[0]
               for tool in attached):
            raise ToolError(
                "longtask.step_remove step carries an attached tool",
                "invalid_state")
    return row, matches[0]


def resolve_advanceable_longtask(store: Store, user_id: str,
                                 selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one running owned long task (advance one step), fail closed."""
    return _resolve_longtask(store, user_id, selector, {"running"}, "running")


def resolve_attachable_longtask(store: Store, user_id: str,
                                selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one not-completed/cancelled owned long task (attach)."""
    return _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted"},
        "attachable")


def validate_attach_step(store: Store, user_id: str, row: dict[str, Any],
                         step_index: int) -> str:
    """Step must exist, not have run, and carry no tool yet.

    Returns the step title for the approval findings/projection.
    Fails closed so a card can never attach to a finished step or
    silently replace an earlier attachment.
    """
    steps = row.get("steps") or []
    if not 0 <= step_index < len(steps):
        raise ToolError("longtask.attach step does not exist", "invalid_state")
    if step_index < int(row.get("current_step", 0)):
        raise ToolError("longtask.attach step already ran", "invalid_state")
    try:
        attached = store.list_long_task_tools(user_id, row["id"])
    except Exception as exc:
        raise ToolError(
            "longtask.attach attachments unavailable", "invalid_state") from exc
    if any(a.get("step_index") == step_index for a in attached):
        raise ToolError(
            "longtask.attach step already has a tool", "invalid_state")
    title = steps[step_index]
    return title[:200] if isinstance(title, str) else ""


def resolve_any_longtask(store: Store, user_id: str,
                         selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned long task in any status (detail), fail closed."""
    return _resolve_longtask(
        store, user_id, selector,
        {"pending", "running", "paused", "interrupted",
         "completed", "cancelled"},
        "known")


def resolve_undoable_longtask(store: Store, user_id: str,
                              selector: dict[str, Any]) -> dict[str, Any]:
    """One owned long task (any status) with a pinned undoable change.

    Returns {"longtask": row, "undo": peek} where peek pins the
    exact history_id/action review saw. No undoable change --
    including a task whose latest change is its creation, whose
    undo would delete it, or a completed step, whose attached
    tool may have run -- raises instead of a destructive card.
    """
    row = resolve_any_longtask(store, user_id, selector)
    peek = store.peek_long_task_undo(user_id, row["id"])
    if peek is None:
        raise ToolError("long task has no undoable change", "no_undo")
    return {"longtask": row, "undo": peek}


def resolve_deletable_longtask(store: Store, user_id: str,
                               selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned long task in any status (delete), fail closed."""
    return resolve_any_longtask(store, user_id, selector)


def _resolve_file(store: Store, user_id: str,
                  selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned file, fail closed on missing/ambiguous."""
    file_id = selector.get("file_id")
    if file_id:
        row = store.get_file(user_id, file_id)
        if row is None:
            raise ToolError("file not found for this user", "not_found")
        return row
    wanted = normalise_text(selector.get("name") or selector.get("query") or "")
    if not wanted:
        raise ToolError("file selector is empty")
    rows = store.list_files(user_id)
    exact = [r for r in rows if normalise_text(r.get("name", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("name", ""))]
    if len(matches) != 1:
        raise ToolError(
            f"file selector matched {len(matches)} owned files",
            "ambiguous_file" if matches else "not_found",
        )
    return matches[0]


def resolve_file_retention_target(
        store: Store, user_id: str,
        selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned file with its current retention state.

    Returns the pinned expectation review puts on the card; the
    retained text itself never leaves through this resolver.
    """
    row = _resolve_file(store, user_id, selector)
    full = store.get_file(user_id, row["id"])
    if full is None:
        raise ToolError("file not found for this user", "not_found")
    retained = bool(full.get("retain_extracted_text"))
    return {
        "file_id": full["id"], "name": full.get("name"),
        "expected_retain": retained,
        "expected_expires_at": (full.get("retention_expires_at")
                                if retained else None),
    }


def _resolve_approval(store: Store, user_id: str,
                      selector: dict[str, Any]) -> dict[str, Any]:
    """Exactly one owned approval, fail closed on missing/ambiguous."""
    approval_id = selector.get("approval_id")
    if approval_id:
        row = store.get_approval(user_id, approval_id)
        if row is None:
            raise ToolError("approval not found for this user", "not_found")
        return row
    wanted = normalise_text(selector.get("query") or "")
    if not wanted:
        raise ToolError("approval selector is empty")
    rows = store.list_approvals(user_id)
    exact = [r for r in rows if normalise_text(r.get("action", "")) == wanted]
    matches = exact or [
        r for r in rows if wanted in normalise_text(r.get("action", ""))]
    if len(matches) != 1:
        raise ToolError(
            f"approval selector matched {len(matches)} owned approvals",
            "ambiguous_approval" if matches else "not_found",
        )
    return matches[0]


# Payload keys that never leave through an approval detail read: pinned
# internal ids/keys and anything secret-shaped. Everything else is a
# bounded scalar summary so the owner can tell what a card would do.
_APPROVAL_SUMMARY_HIDDEN = {
    "idempotency_key", "history_id", "occurrence_key", "user_id",
}


def _approval_argument_summary(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    summary: dict[str, Any] = {}
    for key in sorted(payload)[:20]:
        if not isinstance(key, str) or key in _APPROVAL_SUMMARY_HIDDEN:
            continue
        lowered = key.casefold()
        if key.endswith("_id") or any(
                word in lowered for word in
                ("password", "token", "secret", "credential", "hash")):
            continue
        value = payload[key]
        if isinstance(value, str):
            summary[key] = value[:200]
        elif isinstance(value, bool) or value is None:
            summary[key] = value
        elif isinstance(value, (int, float)) and math.isfinite(value):
            summary[key] = value
        elif isinstance(value, list):
            summary[key] = {"items": len(value)}
        elif isinstance(value, dict):
            summary[key] = {"fields": len(value)}
    return summary


def resolve_memory_review_item(store, user_id, args):
    """Resolve one needs_review derivative by key+kind+title.

    Fail closed on missing/foreign/ambiguous: the approval card must
    name exactly one link, never a guess.
    """
    rows = store.memory_derivatives(user_id, args["key"])
    wanted = normalise_text(args["title"])
    matches = [
        r for r in rows
        if r.get("status") == "needs_review"
        and r.get("kind") == args["kind"]
        and normalise_text(str(r.get("title") or "")) == wanted
    ]
    if not matches:
        raise ToolError(
            "memory review item not found for this user", "not_found")
    if len(matches) > 1:
        raise ToolError(
            "memory review item is ambiguous; name it more exactly",
            "ambiguous")
    return matches[0]


def execute_local_tool(
    store: Store,
    user_id: str,
    tool: str,
    arguments: dict[str, Any],
    now: float,
    *,
    manage_transaction: bool = True,
) -> dict[str, Any]:
    """Execute one validated local tool; write callers control the outer transaction."""
    tool, args = normalize_tool_call(tool, arguments, now)
    if tool == "memory.search":
        rows = store.list_memories(user_id, query=args["query"])[:20]
        result: Any = {
            "items": [
                {
                    "memory_key": row["memory_key"], "value": row["value"],
                    "category": row["category"], "updated_at": row["updated_at"],
                }
                for row in rows
            ],
            "citation_scope": "owner_only",
        }
    elif tool == "file.search":
        rows = RexService(store, clock=lambda: now).search(
            user_id, args["query"], file_id=args["file_id"]
        )[:20]
        result = {"items": rows, "citation_scope": "owner_only"}
    elif tool == "reminder.parse":
        result = {"reminder": parse_reminder(args["text"], now)}
    elif tool == "task.list":
        rows = store.list_tasks(user_id, now=now)
        if args["status"] == "open":
            rows = [r for r in rows if r.get("status") in OPEN_TASK_STATUSES]
        elif args["status"] != "all":
            rows = [r for r in rows if r.get("status") == args["status"]]
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("title", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "title": r["title"],
                    "status": r["status"], "due_at": r["due_at"],
                    "list_name": r.get("list_name", "personal"),
                    "priority": r.get("priority", 0),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "promise.list":
        # Owner-scoped consent-gated promises: category/title/status
        # and times only, no user_id, and nothing created, completed,
        # or cancelled. Query matches category or title locally; the
        # store caps an owner at 500 rows, so total is exact.
        rows = store.list_promises(
            user_id,
            status=None if args["status"] == "all" else args["status"],
        )
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [
                r for r in rows
                if wanted in normalise_text(str(r.get("category", "")))
                or wanted in normalise_text(str(r.get("title", "")))
            ]
        result = {
            "items": [
                {
                    "id": r.get("id"),
                    "category": r.get("category"),
                    "title": str(r.get("title", ""))[:500],
                    "status": r.get("status"),
                    "consent": bool(r.get("consent")),
                    "confirmed_at": r.get("confirmed_at"),
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                    "completed_at": r.get("completed_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "preference.list":
        # Owner-scoped consent-gated preferences: category/key and a
        # bounded value preview only, no user_id, and nothing saved,
        # changed, or deleted. Query matches category, key, or value
        # locally; the store caps an owner at 500 rows, so total is
        # exact.
        rows = store.list_personal_preferences(user_id)
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [
                r for r in rows
                if wanted in normalise_text(str(r.get("category", "")))
                or wanted in normalise_text(str(r.get("key", "")))
                or wanted in normalise_text(str(r.get("value", "")))
            ]
        result = {
            "items": [
                {
                    "category": r.get("category"), "key": r.get("key"),
                    "value": str(r.get("value", ""))[:500],
                    "value_truncated": len(str(r.get("value", ""))) > 500,
                    "consent": bool(r.get("consent")),
                    "confirmed_at": r.get("confirmed_at"),
                    "updated_at": r.get("updated_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "people.list":
        # Owner-scoped registry read: name + aliases only, no user_id,
        # no contact details (none are stored), and nothing merged,
        # added, or contacted. Query matches name or alias locally.
        rows = store.list_people(user_id)
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [
                r for r in rows
                if wanted in normalise_text(r.get("name", ""))
                or any(wanted in normalise_text(alias)
                       for alias in (r.get("aliases") or []))
            ]
        result = {
            "items": [
                {
                    "id": r["id"], "name": r["name"],
                    "aliases": list(r.get("aliases") or [])[:20],
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "people.detail":
        # Owner-scoped exact detail: name + aliases + timestamps
        # only, no user_id and no contact details (none are stored).
        # Missing, foreign, or ambiguous selectors fail closed via
        # _resolve_person; the registry is capped per owner, so the
        # exact-match scan is bounded. Nothing is added, updated,
        # merged, deleted, or contacted.
        rows = [r for r in store.list_people(user_id)
                if isinstance(r, dict)]
        row = _resolve_person(rows, args["person"])
        aliases = row.get("aliases")
        result = {
            "id": row["id"], "name": row["name"],
            "aliases": ([alias for alias in aliases
                         if isinstance(alias, str)][:20]
                        if isinstance(aliases, list) else []),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "goal.list":
        rows = store.list_goals(
            user_id,
            status=None if args["status"] == "all" else args["status"],
        )
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("title", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "title": r["title"],
                    "status": r["status"],
                    "progress": r.get("progress", 0),
                    "target_at": r.get("target_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "brief.local":
        # Local brief only; fail closed when the brief module is absent
        # instead of inventing a summary.
        try:
            from .personal import build_local_brief
        except Exception as exc:
            raise ToolError(
                "brief.local is unavailable in this build",
                "unavailable",
            ) from exc
        result = {
            "brief": build_local_brief(store, user_id, now),
            "citation_scope": "owner_only",
            "live": False,
            "external_delivery": False,
        }
    elif tool == "brief.schedule":
        schedule = store.get_brief_schedule(user_id)
        result = {
            "enabled": bool(schedule.get("enabled")),
            "interval_minutes": schedule.get("interval_minutes"),
            "next_at": schedule.get("next_at"),
            "updated_at": schedule.get("updated_at"),
            "citation_scope": "owner_only",
            "live": False,
            "external_delivery": False,
        }
    elif tool == "notification.preferences":
        prefs = store.get_notification_preferences(user_id)
        quiet = store.notification_quiet_status(user_id, now)
        # Per-type controls (task/brief) live in the store but were
        # invisible from chat, so "are task notifications on?" could
        # not be answered. Project only the control fields: the
        # stored rows also carry user_id/channel_consent internals.
        types = []
        for row in store.get_notification_type_preferences(user_id):
            if not isinstance(row, dict):
                continue
            types.append({
                "kind": str(row.get("kind", ""))[:40],
                "enabled": bool(row.get("enabled")),
                "channel": str(row.get("channel", "in_app"))[:40],
                "digest_after_minutes": row.get("digest_after_minutes"),
                "frequency_cap": row.get("frequency_cap"),
                "window_minutes": row.get("window_minutes"),
                "updated_at": row.get("updated_at"),
            })
        result = {
            "types": types,
            "timezone": prefs.get("timezone"),
            "quiet_enabled": bool(prefs.get("quiet_enabled")),
            "quiet_start": prefs.get("quiet_start"),
            "quiet_end": prefs.get("quiet_end"),
            "quiet_now": bool(quiet.get("quiet")),
            "deliver_at": quiet.get("deliver_at"),
            "updated_at": prefs.get("updated_at"),
            "citation_scope": "owner_only",
            "live": False,
            "external_delivery": False,
        }
    elif tool == "conversation.preferences":
        prefs = store.get_conversation_preferences(user_id)
        result = {
            "enabled": bool(prefs.get("enabled")),
            "max_turns": prefs.get("max_turns"),
            "stored_turns": store.count_conversation_turns(user_id),
            "updated_at": prefs.get("updated_at"),
            "citation_scope": "owner_only",
            "live": False,
            "external_delivery": False,
        }
    elif tool == "occurrence.list":
        row = _resolve_task(store, user_id, args, ALL_TASK_STATUSES, "owned")
        rows = store.list_task_occurrences(user_id, row["id"])
        if args["status"] != "all":
            rows = [r for r in rows if r.get("status") == args["status"]]
        result = {
            "task": {
                "id": row["id"], "title": row["title"],
                "status": row["status"], "due_at": row["due_at"],
                "recurrence": row.get("recurrence"),
            },
            "items": [
                {
                    "due_at": r["due_at"], "status": r["status"],
                    "completed_at": r.get("completed_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "notification.list":
        rows = store.list_notifications(user_id)
        if args["status"] != "all":
            rows = [r for r in rows if r.get("status") == args["status"]]
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("title", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "title": r["title"],
                    "status": r["status"], "due_at": r["due_at"],
                    "snoozed_until": r.get("snoozed_until"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "memory.list":
        rows = store.list_memories(user_id, query=args["query"])
        result = {
            "items": [
                {
                    "memory_key": r["memory_key"], "value": r["value"],
                    "category": r.get("category"),
                    "updated_at": r.get("updated_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "memory.history":
        # Latest bounded slice, presented chronologically. Values are
        # previews (500 chars) so a long value can never blow the
        # result bound; internal history ids / source turns stay out.
        # list_memory_history is owner-scoped and fails closed when
        # the key has no history for this user.
        rows = store.list_memory_history(user_id, args["key"])
        def _preview(snapshot):
            if not isinstance(snapshot, dict):
                return None, False
            value = snapshot.get("value")
            if not isinstance(value, str):
                return None, False
            return value[:500], len(value) > 500
        items = []
        for r in rows[-args["limit"]:]:
            before, before_cut = _preview(r.get("before_snapshot"))
            after, after_cut = _preview(r.get("after_snapshot"))
            snap = r.get("after_snapshot") or r.get("before_snapshot") or {}
            items.append({
                "action": r.get("action"),
                "created_at": r.get("created_at"),
                "undone_at": r.get("undone_at"),
                "before_value": before,
                "after_value": after,
                "values_truncated": before_cut or after_cut,
                "revision": snap.get("revision") if isinstance(snap, dict) else None,
                "source": snap.get("source") if isinstance(snap, dict) else None,
                "origin": snap.get("origin") if isinstance(snap, dict) else None,
                "category": snap.get("category") if isinstance(snap, dict) else None,
                "review_reason": snap.get("review_reason") if isinstance(snap, dict) else None,
            })
        result = {
            "key": args["key"],
            "items": items,
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "task.history":
        # Latest bounded slice, presented chronologically. Snapshot
        # projection is title/status/due_at only -- no history ids,
        # idempotency keys, or user ids. list_task_history is
        # owner-scoped and fails closed without history.
        row = _resolve_task(store, user_id, args, ALL_TASK_STATUSES, "owned")
        rows = store.list_task_history(user_id, row["id"])
        def _snap(snapshot):
            if not isinstance(snapshot, dict):
                return None
            title = snapshot.get("title")
            return {
                "title": title[:500] if isinstance(title, str) else None,
                "status": snapshot.get("status"),
                "due_at": snapshot.get("due_at"),
            }
        result = {
            "task": {
                "id": row["id"], "title": row["title"],
                "status": row["status"], "due_at": row["due_at"],
            },
            "items": [
                {
                    "action": r.get("action"),
                    "created_at": r.get("created_at"),
                    "undone_at": r.get("undone_at"),
                    "before": _snap(r.get("before_snapshot")),
                    "after": _snap(r.get("after_snapshot")),
                }
                for r in rows[-args["limit"]:]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "goal.history":
        # Latest bounded slice, presented chronologically. Snapshot
        # projection is title/status/progress/target_at only -- no
        # history ids, descriptions, or user ids. list_goal_history
        # is owner-scoped and fails closed without history.
        row = _resolve_goal(
            store, user_id, args, {"active", "completed", "archived"}, "owned")
        rows = store.list_goal_history(user_id, row["id"])
        def _goal_snap(snapshot):
            if not isinstance(snapshot, dict):
                return None
            title = snapshot.get("title")
            return {
                "title": title[:500] if isinstance(title, str) else None,
                "status": snapshot.get("status"),
                "progress": snapshot.get("progress"),
                "target_at": snapshot.get("target_at"),
            }
        result = {
            "goal": {
                "id": row["id"], "title": row["title"],
                "status": row["status"], "progress": row["progress"],
                "target_at": row["target_at"],
            },
            "items": [
                {
                    "action": r.get("action"),
                    "created_at": r.get("created_at"),
                    "before": _goal_snap(r.get("before_snapshot")),
                    "after": _goal_snap(r.get("after_snapshot")),
                }
                for r in rows[-args["limit"]:]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "file.list":
        rows = store.list_files(user_id)
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("name", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "name": r["name"],
                    "mime": r.get("mime"),
                    "size_bytes": r.get("size_bytes"),
                    "created_at": r.get("created_at"),
                    "safety_status": r.get("safety_status"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "approval.list":
        # Effective status: a pending card past its expiry is expired,
        # never presented as still actionable. Payload and payload_hash
        # stay out of the projection entirely.
        rows = []
        for r in store.list_approvals(user_id):
            effective = r.get("status")
            if effective == "pending" and (r.get("expires_at") or 0) <= now:
                effective = "expired"
            rows.append({**r, "_effective": effective})
        if args["status"] != "all":
            rows = [r for r in rows if r["_effective"] == args["status"]]
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("action", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "action": r["action"],
                    "status": r["_effective"],
                    "created_at": r.get("created_at"),
                    "expires_at": r.get("expires_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "longtask.list":
        rows = store.list_long_tasks(user_id)
        if args["status"] != "all":
            rows = [r for r in rows if r.get("status") == args["status"]]
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("title", ""))]
        result = {
            "items": [
                {
                    "id": r["id"], "title": r["title"],
                    "status": r["status"],
                    "current_step": r.get("current_step", 0),
                    "total_steps": r.get("total_steps", 0),
                    "progress": r.get("progress", 0),
                    "updated_at": r.get("updated_at"),
                }
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "longtask.detail":
        row = resolve_any_longtask(store, user_id, args)
        steps = row.get("steps") or []
        current = row.get("current_step", 0)
        result = {
            "id": row["id"], "title": row["title"],
            "status": row["status"],
            "current_step": current,
            "total_steps": row.get("total_steps", len(steps)),
            "progress": row.get("progress", 0),
            "steps": [
                {"index": i, "text": str(step)[:200],
                 "state": ("done" if i < current else
                           "current" if i == current and
                           row["status"] not in {"completed", "cancelled"}
                           else "pending")}
                for i, step in enumerate(steps[:20])
            ],
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "citation_scope": "owner_only",
        }
    elif tool == "longtask.history":
        # Latest bounded slice, presented chronologically. Snapshot
        # projection is title/status/current_step/total_steps only
        # -- no step texts, history ids, or user ids.
        # list_long_task_history is owner-scoped and fails closed
        # for a foreign or invented id; a task created before
        # history tracking honestly returns zero items.
        row = resolve_any_longtask(store, user_id, args)
        rows = store.list_long_task_history(user_id, row["id"])
        def _longtask_snap(snapshot):
            if not isinstance(snapshot, dict):
                return None
            title = snapshot.get("title")
            return {
                "title": title[:200] if isinstance(title, str) else None,
                "status": snapshot.get("status"),
                "current_step": snapshot.get("current_step"),
                "total_steps": snapshot.get("total_steps"),
            }
        result = {
            "longtask": {
                "id": row["id"], "title": row["title"],
                "status": row["status"],
                "current_step": row.get("current_step", 0),
                "total_steps": row.get("total_steps", 0),
            },
            "items": [
                {
                    "action": r.get("action"),
                    "created_at": r.get("created_at"),
                    "before": _longtask_snap(r.get("before_snapshot")),
                    "after": _longtask_snap(r.get("after_snapshot")),
                }
                for r in rows[-args["limit"]:]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "task.detail":
        # Owner-scoped projection: no user_id, idempotency key,
        # recurrence anchor, or review reason leaves the store.
        row = _resolve_task(store, user_id, args, ALL_TASK_STATUSES, "owned")
        result = {
            "id": row["id"], "title": row["title"],
            "status": row["status"], "due_at": row["due_at"],
            "recurrence": row.get("recurrence"),
            "repeat_minutes": row.get("repeat_minutes", 0),
            "timezone": row.get("timezone"),
            "list_name": row.get("list_name", "personal"),
            "priority": row.get("priority", 0),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "completed_at": row.get("completed_at"),
            "last_fired_at": row.get("last_fired_at"),
            "citation_scope": "owner_only",
        }
    elif tool == "goal.detail":
        # Owner-scoped projection; description truncated, no user_id.
        row = _resolve_goal(
            store, user_id, args,
            {"active", "completed", "archived"}, "owned")
        description = row.get("description")
        result = {
            "id": row["id"], "title": row["title"],
            "description": (description[:2000]
                            if isinstance(description, str) else None),
            "status": row["status"],
            "progress": row.get("progress", 0),
            "target_at": row.get("target_at"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "completed_at": row.get("completed_at"),
            "citation_scope": "owner_only",
        }
    elif tool == "memory.detail":
        # Exact owned key only; value truncated, provenance summary
        # (category/source/origin/revision) without source turns or
        # user ids. Missing or foreign keys fail closed.
        rows = [r for r in store.list_memories(user_id, query=args["key"])
                if r.get("memory_key") == args["key"]]
        if len(rows) != 1:
            raise ToolError("memory not found for this user", "not_found")
        row = rows[0]
        value = row.get("value")
        result = {
            "memory_key": row["memory_key"],
            "value": value[:2000] if isinstance(value, str) else None,
            "value_truncated": isinstance(value, str) and len(value) > 2000,
            "category": row.get("category"),
            "person": row.get("person"),
            "source": row.get("source"),
            "origin": row.get("origin"),
            "revision": row.get("revision"),
            "consent": bool(row.get("consent")),
            "confirmed_at": row.get("confirmed_at"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "citation_scope": "owner_only",
        }
    elif tool == "memory.derivatives":
        # Exact owned key only; linked local derivatives (tasks /
        # notifications / brief registrations) as kind/title/status
        # only -- no derivative ids, reference ids, or user ids.
        # Missing or foreign keys fail closed instead of returning
        # an empty list that could be mistaken for "nothing linked".
        # Read-only: nothing is invalidated, cancelled, or deleted.
        rows = [r for r in store.list_memories(user_id, query=args["key"])
                if r.get("memory_key") == args["key"]]
        if len(rows) != 1:
            raise ToolError("memory not found for this user", "not_found")
        derivatives = store.memory_derivatives(
            user_id, args["key"],
            include_inactive=args["include_inactive"])
        counts: dict[str, int] = {}
        for r in derivatives:
            status = r.get("status")
            if isinstance(status, str):
                counts[status] = counts.get(status, 0) + 1
        result = {
            "key": args["key"],
            "include_inactive": args["include_inactive"],
            "items": [
                {
                    "kind": r.get("kind"),
                    "title": (r["title"][:200]
                              if isinstance(r.get("title"), str) else None),
                    "title_truncated": (
                        isinstance(r.get("title"), str)
                        and len(r["title"]) > 200),
                    "status": r.get("status"),
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                }
                for r in derivatives[:args["limit"]]
            ],
            "total": len(derivatives),
            "status_counts": counts,
            "truncated": len(derivatives) > args["limit"],
            "citation_scope": "owner_only",
        }
    elif tool == "memory.review":
        # Needs-review links across the owner's memories, oldest
        # first; key/kind/truncated title/times only -- no derivative
        # or reference ids, no user id. Read-only: a review is never
        # resolved, cancelled, or deleted through this read, and an
        # empty queue is reported honestly as total=0.
        queue = store.memory_review_queue(user_id, args["limit"])
        items = queue.get("items") or []
        total = queue.get("total")
        if not isinstance(total, int) or isinstance(total, bool) \
                or total < len(items):
            total = len(items)
        result = {
            "items": [
                {
                    "key": r.get("memory_key"),
                    "kind": r.get("kind"),
                    "title": (r["title"][:200]
                              if isinstance(r.get("title"), str) else None),
                    "title_truncated": (
                        isinstance(r.get("title"), str)
                        and len(r["title"]) > 200),
                    "status": "needs_review",
                    "created_at": r.get("created_at"),
                    "updated_at": r.get("updated_at"),
                }
                for r in items[:args["limit"]]
            ],
            "total": total,
            "truncated": total > len(items[:args["limit"]]),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "calendar.list":
        # Owner-scoped confirmed local events overlapping the window
        # (an event already running counts); project title/times/
        # truncated location only -- raw rows carry ids, user_id and
        # descriptions that never leave through this read. Local
        # calendar only: no provider sync, invite, or delivery.
        data = store.list_calendar_events(
            user_id, start_at=now, end_at=now + args["days"] * 86400,
            now=now)
        rows = data.get("items") or []
        def _event(r):
            title = r.get("title")
            location = r.get("location")
            return {
                "title": title[:200] if isinstance(title, str) else None,
                "title_truncated": isinstance(title, str)
                                   and len(title) > 200,
                "start_at": r.get("start_at"),
                "end_at": r.get("end_at"),
                "start_local": r.get("start_local"),
                "end_local": r.get("end_local"),
                "timezone": r.get("timezone"),
                "location": location[:200]
                            if isinstance(location, str) and location
                            else None,
                "location_truncated": isinstance(location, str)
                                      and len(location) > 200,
                "status": r.get("status"),
            }
        result = {
            "window": {"start_at": data.get("start_at"),
                       "end_at": data.get("end_at"),
                       "days": args["days"]},
            "items": [_event(r) for r in rows[:args["limit"]]],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "file.detail":
        # Metadata projection only: no content, sha256, overview, or
        # user_id leaves the store through a detail read.
        row = _resolve_file(store, user_id, args)
        result = {
            "id": row["id"], "name": row["name"],
            "mime": row.get("mime"),
            "format": row.get("format"),
            "size_bytes": row.get("size_bytes"),
            "created_at": row.get("created_at"),
            "safety_status": row.get("safety_status"),
            "citation_scope": "owner_only",
        }
    elif tool == "file.summarise":
        # Deterministic local extractive summary of exactly one owned
        # file: verbatim cited passages, figures, recommendations,
        # and possible contradictions, every list and text bounded
        # here because the summariser's recommendation/figure lists
        # are not. No source hash or user_id leaves; instructions
        # inside the file are data, never executed; nothing is
        # deleted, retained, or sent.
        from .documents import DocumentError, summarise_document
        row = _resolve_file(store, user_id, args)
        full = store.get_file(user_id, row["id"])
        if full is None:
            raise ToolError("file not found for this user", "not_found")
        try:
            summary = summarise_document(
                full["id"], full.get("name") or "",
                full.get("mime") or "", full.get("content") or "",
                content_encoding=full.get("content_encoding") or "utf8",
                max_items=args["max_items"], focus=args.get("focus"),
                language=args.get("language", "auto"))
        except DocumentError as exc:
            raise ToolError(
                f"file.summarise failed: {exc}", exc.code) from exc

        def _passages(items: Any, cap: int) -> list[dict[str, Any]]:
            return [
                {"text": str(item.get("text") or "")[:500],
                 "citation": str(item.get("citation") or "")[:200]}
                for item in (items or [])[:cap] if isinstance(item, dict)
            ]

        result = {
            "id": full["id"], "name": full.get("name"),
            "format": summary.get("format"),
            "summary": _passages(summary.get("summary"), args["max_items"]),
            "figures": [
                {"value": str(item.get("value") or "")[:50],
                 "citation": str(item.get("citation") or "")[:200]}
                for item in (summary.get("figures") or [])[:50]
                if isinstance(item, dict)
            ],
            "recommendations": _passages(
                summary.get("recommendations"), 20),
            "possible_contradictions": [
                {"label": str(item.get("label") or "")[:100],
                 "claims": [
                     {"value": str(claim.get("value") or "")[:50],
                      "citation": str(claim.get("citation") or "")[:200]}
                     for claim in (item.get("claims") or [])[:10]
                     if isinstance(claim, dict)
                 ]}
                for item in (summary.get("possible_contradictions")
                             or [])[:10]
                if isinstance(item, dict)
            ],
            "method": summary.get("method"),
            "language": summary.get("language"),
            "labels": summary.get("labels"),
            "focus_applied": bool(summary.get("focus_applied")),
            "summary_length": summary.get("summary_length"),
            "warnings": [str(w)[:300]
                         for w in (summary.get("warnings") or [])[:5]],
            "data_only": True,
            "instructions_executed": False,
            "citation_scope": "owner_only",
        }
    elif tool == "notification.detail":
        # Any status; bounded snooze/read history, no task_id,
        # occurrence_key, or user_id. Never snoozes or marks read.
        row = _resolve_notification(
            store, user_id, args,
            {"unread", "snoozed", "read", "cancelled"}, "known")
        history = row.get("history") or []
        result = {
            "id": row["id"], "title": row["title"],
            "status": row["status"],
            "due_at": row.get("due_at"),
            "original_due_at": row.get("original_due_at"),
            "created_at": row.get("created_at"),
            "read_at": row.get("read_at"),
            "snoozed_until": row.get("snoozed_until"),
            "history": [
                {"action": h.get("action"),
                 "original_due_at": h.get("original_due_at"),
                 "due_at": h.get("due_at"),
                 "created_at": h.get("created_at")}
                for h in history[-20:] if isinstance(h, dict)
            ],
            "history_total": len(history),
            "citation_scope": "owner_only",
        }
    elif tool == "approval.detail":
        # One owned approval in any status; effective status (a
        # pending card past expiry is expired, never actionable), a
        # bounded argument summary, and no payload hash, pinned ids,
        # or secret-shaped fields. Never approves or executes.
        row = _resolve_approval(store, user_id, args)
        effective = row.get("status")
        if effective == "pending" and (row.get("expires_at") or 0) <= now:
            effective = "expired"
        result = {
            "id": row["id"], "action": row["action"],
            "status": effective,
            "actionable": effective == "pending",
            "created_at": row.get("created_at"),
            "expires_at": row.get("expires_at"),
            "used_at": row.get("used_at"),
            "arguments": _approval_argument_summary(row.get("payload")),
            "citation_scope": "owner_only",
        }
    elif tool == "approval.cancel":
        # Execution requires the review-pinned form: a bare selector
        # never rejects anything. The target is re-resolved and must
        # still be the same card, in the same status, the user saw;
        # rejection runs inside the approval transaction and the
        # original action is never executed or approved.
        if "expected_action" not in args:
            raise ToolError(
                "approval.cancel needs review-pinned arguments",
                "invalid_state")
        row = resolve_cancellable_approval(store, user_id, args, now)
        if row.get("action") != args["expected_action"] \
                or row.get("status") != args.get("expected_status",
                                                 "pending") \
                or float(row.get("created_at") or 0) \
                != args["expected_created_at"]:
            raise ToolError(
                "approval changed after review", "invalid_state")
        rejected = store.reject_approval(
            user_id, row["id"], now,
            _manage_transaction=manage_transaction)
        result = {
            "action": rejected.get("action"),
            "status": rejected.get("status"),
            "executed": False,
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "brief.outbox":
        # Delivery ledger metadata only: status/due/created/claimed,
        # no ids and no brief content (none is stored). Local only;
        # nothing is claimed, sent, or marked by this read.
        rows = store.list_brief_outbox(user_id, 1000)
        if args["status"] != "all":
            rows = [r for r in rows if r.get("status") == args["status"]]
        result = {
            "items": [
                {"status": r.get("status"),
                 "due_at": r.get("due_at"),
                 "created_at": r.get("created_at"),
                 "claimed_at": r.get("claimed_at")}
                for r in rows[:args["limit"]]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "delivery": "local_outbox",
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "followup.local":
        # Owner-scoped missed window from the store; project title/
        # status/due only -- raw rows carry ids, user_id, occurrence
        # keys and idempotency keys that never leave through this
        # read. Missed promises are the store's visible overdue
        # occurrence prompts (acknowledged/snoozed ones stay hidden).
        data = store.follow_up(user_id, days=args["days"], now=now)
        def _missed(rows):
            return [
                {"title": (r["title"][:200]
                           if isinstance(r.get("title"), str) else None),
                 "title_truncated": (
                     isinstance(r.get("title"), str)
                     and len(r["title"]) > 200),
                 "status": r.get("status"),
                 "due_at": r.get("due_at")}
                for r in rows[:args["limit"]]
            ]
        tasks = data.get("tasks") or []
        reminders = data.get("reminders") or []
        promises = data.get("promises") or []
        result = {
            "window": data.get("window"),
            "tasks": _missed(tasks),
            "reminders": _missed(reminders),
            "promises": _missed(promises),
            "counts": {"tasks": len(tasks),
                       "reminders": len(reminders),
                       "promises": len(promises)},
            # The store caps missed promises at 1000, so a full page
            # may hide more even when it fits the display limit.
            "truncated": (len(tasks) > args["limit"]
                          or len(reminders) > args["limit"]
                          or len(promises) > args["limit"]
                          or len(promises) >= 1000),
            "promises_tracked": True,
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "upcoming.local":
        # Owner-scoped forward window from the store; project title/
        # status/due (goals: title/status/progress/target) only --
        # raw rows carry ids, user_id, descriptions and idempotency
        # keys that never leave through this read.
        data = store.upcoming(user_id, days=args["days"], now=now)
        def _soon(rows, due_key="due_at"):
            return [
                {"title": (r["title"][:200]
                           if isinstance(r.get("title"), str) else None),
                 "title_truncated": (
                     isinstance(r.get("title"), str)
                     and len(r["title"]) > 200),
                 "status": r.get("status"),
                 due_key: r.get(due_key)}
                for r in rows[:args["limit"]]
            ]
        tasks = data.get("tasks") or []
        reminders = data.get("reminders") or []
        goals = data.get("goals") or []
        goal_items = _soon(goals, "target_at")
        for item, row in zip(goal_items, goals):
            item["progress"] = row.get("progress")
        result = {
            "window": data.get("window"),
            "tasks": _soon(tasks),
            "reminders": _soon(reminders),
            "goals": goal_items,
            "counts": {"tasks": len(tasks),
                       "reminders": len(reminders),
                       "goals": len(goals)},
            "truncated": (len(tasks) > args["limit"]
                          or len(reminders) > args["limit"]
                          or len(goals) > args["limit"]),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "calendar.detail":
        # Owner-scoped projection, any status: description/location
        # truncated, no user_id; local calendar only, no provider
        # sync, invite, or delivery, and nothing is mutated.
        row = _resolve_calendar_event(store, user_id, args)
        description = row.get("description")
        location = row.get("location")
        result = {
            "id": row["id"], "title": row["title"],
            "description": (description[:2000]
                            if isinstance(description, str) else None),
            "description_truncated": isinstance(description, str)
                                     and len(description) > 2000,
            "location": (location[:500]
                         if isinstance(location, str) and location
                         else None),
            "location_truncated": isinstance(location, str)
                                  and len(location) > 500,
            "start_at": row.get("start_at"),
            "end_at": row.get("end_at"),
            "start_local": row.get("start_local"),
            "end_local": row.get("end_local"),
            "timezone": row.get("timezone"),
            "status": row.get("status"),
            "buffer_before_minutes": row.get("buffer_before_minutes"),
            "buffer_after_minutes": row.get("buffer_after_minutes"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool in {"conversation.history", "conversation.search"}:
        # Opt-in stored turns only, owner-scoped by the store.
        # Project role/truncated content/time -- raw rows carry ids,
        # user_id and a context blob that never leave through here.
        # Search scans at most the 100 turns the preferences cap
        # allows storing, newest matches first, then chronological.
        prefs = store.get_conversation_preferences(user_id)
        stored = store.count_conversation_turns(user_id)
        if tool == "conversation.history":
            rows = store.list_conversation(user_id, args["limit"])
            matched = stored
        else:
            wanted = normalise_text(args["query"])
            pool = store.list_conversation(user_id, 100) if stored else []
            hits = [r for r in pool
                    if wanted and wanted in normalise_text(
                        r.get("content") or "")]
            matched = len(hits)
            rows = hits[-args["limit"]:]
        def _turn(r):
            content = r.get("content")
            return {
                "role": r.get("role") if r.get("role") in
                        {"user", "assistant"} else None,
                "content": content[:1000]
                           if isinstance(content, str) else None,
                "content_truncated": isinstance(content, str)
                                     and len(content) > 1000,
                "created_at": r.get("created_at"),
            }
        result = {
            "enabled": bool(prefs.get("enabled")),
            "stored_turns": stored,
            "matched": matched,
            "items": [_turn(r) for r in rows],
            "truncated": matched > len(rows),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "data.summary":
        # Counts only from the store; no content, ids, titles, or
        # export payload can leave through this read.
        result = {
            **store.data_summary(user_id, now),
            "live": False,
            "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "audit.list":
        # Latest bounded slice chronologically; only event name and
        # time are projected. A broken hash chain is reported as
        # chain_ok false, never presented as trustworthy.
        rows = store.list_audit(user_id)
        if args["query"]:
            wanted = normalise_text(args["query"])
            rows = [r for r in rows
                    if wanted in normalise_text(r.get("event", ""))]
        result = {
            "items": [
                {"event": r.get("event"),
                 "created_at": r.get("created_at")}
                for r in rows[-args["limit"]:]
            ],
            "total": len(rows),
            "truncated": len(rows) > args["limit"],
            "chain_ok": bool(store.verify_audit(user_id)),
            "citation_scope": "owner_only",
        }
    elif tool == "task.create":
        idempotency_key = args["idempotency_key"] or "tool-" + sha256(
            canonical_json({"user_id": user_id, "tool": tool, "arguments": args})
        )[:40]
        result = store.create_task(
            user_id,
            args["title"],
            args["due_at"],
            args["repeat_minutes"],
            now=now,
            recurrence=args["recurrence"],
            timezone_name=args["timezone"],
            list_name=args["list_name"],
            priority=args["priority"],
            position=args["position"],
            idempotency_key=idempotency_key,
            _manage_transaction=manage_transaction,
        )
    elif tool == "calendar.create":
        # confirm_conflicts stays False: the approval card approved
        # this event, not an unseen double-booking, so a conflict
        # (including replaying an already-created identical event)
        # fails closed with a visible error instead of duplicating.
        try:
            created = store.create_calendar_event(
                user_id, args["title"], args["start_at"], args["end_at"],
                timezone_name=args["timezone"], location=args["location"],
                description=args["description"], now=now,
                _manage_transaction=manage_transaction,
            )
        except CalendarError as exc:
            raise ToolError(str(exc), exc.code) from exc
        item = created["item"]
        result = {
            "item": {
                "title": item["title"][:200],
                "start_at": item["start_at"], "end_at": item["end_at"],
                "start_local": item["start_local"],
                "end_local": item["end_local"],
                "timezone": item["timezone"],
                "location": item["location"][:200],
                "status": item["status"],
            },
            "conflicts": [],
            "live": False,
            "external_action": False,
        }
    elif tool == "reminder.create":
        # Same idempotency discipline as task.create: replaying an
        # approved payload returns the existing reminder, never a copy.
        idempotency_key = "tool-" + sha256(
            canonical_json({"user_id": user_id, "tool": tool, "arguments": args})
        )[:40]
        result = store.create_task(
            user_id,
            args["title"],
            args["due_at"],
            args["repeat_minutes"],
            now=now,
            recurrence=args["recurrence"],
            timezone_name=args["timezone"],
            idempotency_key=idempotency_key,
            _manage_transaction=manage_transaction,
        )
    elif tool in {"task.complete", "task.reschedule", "reminder.cancel"}:
        row = resolve_open_task(store, user_id, args)
        changes: dict[str, Any] = {}
        if tool == "task.complete":
            changes["status"] = "done"
        elif tool == "reminder.cancel":
            changes["status"] = "cancelled"
        else:
            changes["due_at"] = args["due_at"]
        result = store.update_task(
            user_id, row["id"], now=now,
            _manage_transaction=manage_transaction, **changes,
        )
        if result is None:
            raise ToolError("task not found for this user", "not_found")
    elif tool == "people.merge":
        # Only the pinned form may execute: re-resolve every person
        # by id and require the exact names/aliases the card showed,
        # so a registry change after approval fails closed instead
        # of merging identities the user never saw together.
        if not isinstance(args.get("target"), dict):
            raise ToolError("people.merge needs the pinned approval form")
        rows = {row["id"]: row for row in store.list_people(user_id)
                if isinstance(row, dict)}
        for pinned in [args["target"], *args["sources"]]:
            row = rows.get(pinned["person_id"])
            if row is None:
                raise ToolError("person not found for this user", "not_found")
            if row.get("name") != pinned["expected_name"] or sorted(
                    row.get("aliases") or []) != sorted(
                    pinned["expected_aliases"]):
                raise ToolError(
                    "person changed after approval", "stale_approval")
        try:
            merged = store.merge_people(
                user_id, args["target"]["person_id"],
                [item["person_id"] for item in args["sources"]],
                now=now, confirm=True,
                _manage_transaction=manage_transaction,
            )
        except ProvenanceError as exc:
            raise ToolError(str(exc), exc.code) from exc
        person = merged.get("item") or {}
        result = {
            "id": person.get("id"), "name": person.get("name"),
            "aliases": list(person.get("aliases") or [])[:20],
            "merged_count": merged.get("merged_count"),
            "updated_memory_count": merged.get("updated_memory_count"),
            "created_at": person.get("created_at"),
            "updated_at": person.get("updated_at"),
            "live": False, "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "people.add":
        # Duplicate identity / registry cap fail closed here too, not
        # only in proposal review (state may change after the card);
        # replaying the same approved payload hits the duplicate gate
        # instead of registering the person twice.
        try:
            person = store.create_person(
                user_id, args["name"], args["aliases"], now=now,
                _manage_transaction=manage_transaction,
            )
        except ProvenanceError as exc:
            raise ToolError(str(exc), exc.code) from exc
        result = {
            "id": person["id"], "name": person["name"],
            "aliases": list(person.get("aliases") or [])[:20],
            "created_at": person.get("created_at"),
            "updated_at": person.get("updated_at"),
            "live": False, "external_delivery": False,
            "citation_scope": "owner_only",
        }
    elif tool == "task.update":
        # Re-resolve open at execution; a no-op edit (every supplied
        # field already equal) fails closed instead of writing
        # history for a change that is not one.
        row = resolve_open_task(store, user_id, args)
        changes: dict[str, Any] = {}
        if "priority" in args and args["priority"] != row.get("priority", 0):
            changes["priority"] = args["priority"]
        if "list_name" in args and normalise_text(
                args["list_name"]) != normalise_text(
                row.get("list_name", "")):
            changes["list_name"] = args["list_name"]
        if not changes:
            raise ToolError("task.update is unchanged", "no_change")
        result = store.update_task(
            user_id, row["id"], now=now,
            _manage_transaction=manage_transaction, **changes,
        )
        if result is None:
            raise ToolError("task not found for this user", "not_found")
    elif tool == "task.repeat":
        # Re-resolve open at execution; an already-equal recurrence
        # fails closed instead of writing history for a change
        # that is not one. Due time/title/status stay untouched;
        # the store recomputes the recurrence anchor from the
        # existing due time and timezone.
        row = resolve_open_task(store, user_id, args)
        if (row.get("recurrence") or "none") == args["recurrence"] and \
                int(row.get("repeat_minutes", 0)) == args["repeat_minutes"]:
            raise ToolError("task.repeat is unchanged", "no_change")
        result = store.update_task(
            user_id, row["id"], now=now,
            repeat_minutes=args["repeat_minutes"],
            recurrence=args["recurrence"],
            _manage_transaction=manage_transaction,
        )
        if result is None:
            raise ToolError("task not found for this user", "not_found")
    elif tool in {"task.reopen", "task.rename"}:
        # Re-resolve at execution: state may have changed after the
        # approval card, and a stale transition or a no-op rename must
        # fail closed instead of mutating the wrong task.
        if tool == "task.reopen":
            row = resolve_reopenable_task(store, user_id, args)
            changes = {"status": "pending", "due_at": args["due_at"]}
        else:
            row = resolve_open_task(store, user_id, args)
            if normalise_text(row.get("title", "")) == normalise_text(
                    args["new_title"]):
                raise ToolError("task.rename new_title is unchanged",
                                "no_change")
            changes = {"title": args["new_title"]}
        result = store.update_task(
            user_id, row["id"], now=now,
            _manage_transaction=manage_transaction, **changes,
        )
        if result is None:
            raise ToolError("task not found for this user", "not_found")
    elif tool == "goal.create":
        result = store.create_goal(
            user_id,
            args["title"],
            args["description"],
            args["target_at"],
            now=now,
            _manage_transaction=manage_transaction,
        )
    elif tool == "goal.complete":
        row = resolve_active_goal(store, user_id, args)
        result = store.complete_goal(
            user_id, row["id"], now, _manage_transaction=manage_transaction
        )
    elif tool in {"goal.progress", "goal.archive", "goal.reopen"}:
        # Re-resolve at execution: state may have changed after the
        # approval card, and a stale transition must fail closed
        # instead of mutating a goal in the wrong status.
        if tool == "goal.progress":
            row = resolve_active_goal(store, user_id, args)
            changes = {"progress": args["progress"]}
        elif tool == "goal.archive":
            row = resolve_archivable_goal(store, user_id, args)
            changes = {"status": "archived"}
        else:
            row = resolve_reopenable_goal(store, user_id, args)
            changes = {"status": "active"}
            if row.get("status") == "completed":
                # A reopened completed goal starts again from zero;
                # an archived goal keeps the progress it had.
                changes["progress"] = 0
        result = store.update_goal(
            user_id, row["id"], changes, now,
            _manage_transaction=manage_transaction,
        )
    elif tool == "goal.update":
        # Re-resolve active at execution; a no-op edit (every supplied
        # field already equal) fails closed instead of writing history
        # for a change that is not one.
        row = resolve_active_goal(store, user_id, args)
        changes: dict[str, Any] = {}
        if "new_title" in args:
            changes["title"] = args["new_title"]
        if "description" in args:
            changes["description"] = args["description"]
        if "target_at" in args:
            changes["target_at"] = args["target_at"]
        if all(row.get(key) == value for key, value in changes.items()):
            raise ToolError("goal.update changes nothing", "no_change")
        result = store.update_goal(
            user_id, row["id"], changes, now,
            _manage_transaction=manage_transaction,
        )
    elif tool == "memory.remember":
        # A remember must never silently overwrite: an existing key is
        # a correction (memory.correct), so fail closed here too, not
        # only in proposal review (state may change after approval).
        rows = store.list_memories(user_id, query=args["key"])
        if any(row.get("memory_key") == args["key"] for row in rows
               if isinstance(row, dict)):
            raise ToolError(
                "memory key already exists; use memory.correct",
                "already_exists")
        result = store.save_memory(
            user_id, args["key"], args["value"],
            source="user_approved_proposal", confidence=1.0, now=now,
            _manage_transaction=manage_transaction,
        )
    elif tool == "followup.unsnooze":
        # Execution only after exact-payload approval and only in
        # the review-pinned form: the prompt must still be the
        # same snoozed owned missed promise with the same
        # snoozed_until, so a stale or replayed card fails closed
        # instead of resurrecting a pending/acknowledged prompt or
        # cancelling a newer snooze. Unsnoozing only re-shows the
        # local prompt; the task/reminder is never completed,
        # cancelled, or rescheduled.
        if "promise_id" not in args:
            raise ToolError(
                "followup.unsnooze needs review-pinned arguments",
                "invalid_arguments")
        rows = store.list_missed_promises(user_id, now, limit=1000)
        matches = [row for row in rows
                   if isinstance(row, dict)
                   and row.get("id") == args["promise_id"]]
        if (len(rows) >= 1000 or len(matches) != 1
                or matches[0].get("status") != "snoozed"
                or matches[0].get("title") != args["expected_title"]
                or float(matches[0].get("due_at") or 0)
                != args["expected_due_at"]
                or float(matches[0].get("snoozed_until") or 0)
                != args["expected_snoozed_until"]):
            raise ToolError(
                "followup.unsnooze target changed since review",
                "stale")
        saved = store.unsnooze_missed_promise(
            user_id, args["promise_id"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "title": str(saved.get("title", ""))[:200],
            "due_at": saved.get("due_at"),
            "status": saved.get("status"),
            "snoozed_until": saved.get("snoozed_until"),
            "live": False, "external_delivery": False,
        }
    elif tool == "followup.snooze":
        # Execution only after exact-payload approval and only in the
        # review-pinned form: the prompt must still be the same
        # visible (pending) owned missed promise, so a stale or
        # replayed card fails closed instead of snoozing a
        # different, rescheduled, already-snoozed, or acknowledged
        # prompt. Snoozing hides only the local prompt for the
        # approved bounded minutes; the underlying task/reminder is
        # never completed, cancelled, or rescheduled.
        if "promise_id" not in args:
            raise ToolError(
                "followup.snooze needs review-pinned arguments",
                "invalid_arguments")
        rows = store.list_missed_promises(
            user_id, now, visible_only=True, limit=1000)
        matches = [row for row in rows
                   if isinstance(row, dict)
                   and row.get("id") == args["promise_id"]]
        if (len(rows) >= 1000 or len(matches) != 1
                or matches[0].get("status") != "pending"
                or matches[0].get("title") != args["expected_title"]
                or float(matches[0].get("due_at") or 0)
                != args["expected_due_at"]):
            raise ToolError(
                "followup.snooze target changed since review",
                "stale")
        saved = store.snooze_missed_promise(
            user_id, args["promise_id"], args["minutes"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "title": str(saved.get("title", ""))[:200],
            "due_at": saved.get("due_at"),
            "status": saved.get("status"),
            "snoozed_until": saved.get("snoozed_until"),
            "minutes": args["minutes"],
            "live": False, "external_delivery": False,
        }
    elif tool == "followup.acknowledge":
        # Execution only after exact-payload approval and only in the
        # review-pinned form: the prompt must still be the same
        # visible (pending) owned missed promise, so a stale or
        # replayed card fails closed instead of acknowledging a
        # different, rescheduled, snoozed, or already-acknowledged
        # prompt. Acknowledgement hides only the local prompt; the
        # underlying task/reminder is never completed or cancelled.
        if "promise_id" not in args:
            raise ToolError(
                "followup.acknowledge needs review-pinned arguments",
                "invalid_arguments")
        rows = store.list_missed_promises(
            user_id, now, visible_only=True, limit=1000)
        matches = [row for row in rows
                   if isinstance(row, dict)
                   and row.get("id") == args["promise_id"]]
        if (len(rows) >= 1000 or len(matches) != 1
                or matches[0].get("status") != "pending"
                or matches[0].get("title") != args["expected_title"]
                or float(matches[0].get("due_at") or 0)
                != args["expected_due_at"]):
            raise ToolError(
                "followup.acknowledge target changed since review",
                "stale")
        saved = store.acknowledge_missed_promise(
            user_id, args["promise_id"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "title": str(saved.get("title", ""))[:200],
            "due_at": saved.get("due_at"),
            "status": saved.get("status"),
            "acknowledged_at": saved.get("acknowledged_at"),
            "live": False, "external_delivery": False,
        }
    elif tool in {"followup.complete", "followup.reschedule",
                  "followup.drop"}:
        # Execution only after exact-payload approval and only in the
        # review-pinned form: the prompt must still be the same
        # visible (pending) owned missed promise, so a stale or
        # replayed card fails closed instead of completing, moving,
        # or dropping a different, rescheduled, snoozed, or
        # acknowledged occurrence. The pinned promise id re-resolves
        # to its task/occurrence internally; exactly that one
        # occurrence changes (drop = cancel semantics) and a
        # recurring series is preserved. Atomic with the approval
        # transaction via _manage_transaction.
        if "promise_id" not in args:
            raise ToolError(
                f"{tool} needs review-pinned arguments",
                "invalid_arguments")
        rows = store.list_missed_promises(
            user_id, now, visible_only=True, limit=1000)
        matches = [row for row in rows
                   if isinstance(row, dict)
                   and row.get("id") == args["promise_id"]]
        if (len(rows) >= 1000 or len(matches) != 1
                or matches[0].get("status") != "pending"
                or matches[0].get("title") != args["expected_title"]
                or float(matches[0].get("due_at") or 0)
                != args["expected_due_at"]):
            raise ToolError(
                f"{tool} target changed since review", "stale")
        row = matches[0]
        if tool == "followup.complete":
            updated = store.complete_occurrence(
                user_id, row["task_id"], row["occurrence_key"],
                now=now, _manage_transaction=manage_transaction)
        elif tool == "followup.drop":
            updated = store.cancel_occurrence(
                user_id, row["task_id"], row["occurrence_key"],
                now=now, _manage_transaction=manage_transaction)
        else:
            updated = store.reschedule_occurrence(
                user_id, row["task_id"], row["occurrence_key"],
                args["new_due_at"], now=now,
                _manage_transaction=manage_transaction)
        occurrence = updated.get("occurrence") or {}
        result = {
            "title": args["expected_title"][:200],
            "due_at": occurrence.get("due_at",
                                     args["expected_due_at"]),
            "status": occurrence.get("status"),
            "series_preserved": bool(updated.get("series_preserved")),
            "live": False, "external_delivery": False,
        }
    elif tool == "promise.cancel":
        # Execution only after exact-payload approval and only in the
        # review-pinned form: the row must still be the same pending
        # owned promise, so a stale or replayed card fails closed
        # instead of cancelling a different or already-closed promise.
        if "promise_id" not in args:
            raise ToolError(
                "promise.cancel needs review-pinned arguments",
                "invalid_arguments")
        rows = [row for row in store.list_promises(user_id)
                if isinstance(row, dict)
                and row.get("id") == args["promise_id"]]
        if (len(rows) != 1 or rows[0].get("status") != "pending"
                or rows[0].get("category") != args["expected_category"]
                or rows[0].get("title") != args["expected_title"]):
            raise ToolError(
                "promise.cancel target changed since review",
                "stale")
        saved = store.set_promise_status(
            user_id, args["promise_id"], "cancelled", now=now,
            confirm=True, _manage_transaction=manage_transaction,
        )
        result = {
            "id": saved.get("id"),
            "category": saved.get("category"),
            "title": str(saved.get("title", ""))[:500],
            "status": saved.get("status"),
            "completed_at": saved.get("completed_at"),
            "live": False, "external_delivery": False,
        }
    elif tool == "promise.complete":
        # Execution only after exact-payload approval and only in the
        # review-pinned form: the row must still be the same pending
        # owned promise, so a stale or replayed card fails closed
        # instead of completing a different or already-closed promise.
        if "promise_id" not in args:
            raise ToolError(
                "promise.complete needs review-pinned arguments",
                "invalid_arguments")
        rows = [row for row in store.list_promises(user_id)
                if isinstance(row, dict)
                and row.get("id") == args["promise_id"]]
        if (len(rows) != 1 or rows[0].get("status") != "pending"
                or rows[0].get("category") != args["expected_category"]
                or rows[0].get("title") != args["expected_title"]):
            raise ToolError(
                "promise.complete target changed since review",
                "stale")
        saved = store.set_promise_status(
            user_id, args["promise_id"], "completed", now=now,
            confirm=True, _manage_transaction=manage_transaction,
        )
        result = {
            "id": saved.get("id"),
            "category": saved.get("category"),
            "title": str(saved.get("title", ""))[:500],
            "status": saved.get("status"),
            "completed_at": saved.get("completed_at"),
            "live": False, "external_delivery": False,
        }
    elif tool == "promise.add":
        # Consent-gated personal promise: execution only happens
        # after exact-payload approval, and that approval is the
        # explicit consent recorded with the row. An identical
        # pending promise (normalised category+title) fails closed
        # here too, not only in review, so a replayed card cannot
        # record the same promise twice. A completed/cancelled twin
        # does not block recording it again.
        wanted = (normalise_text(args["category"]),
                  normalise_text(args["title"]))
        for row in store.list_promises(user_id, status="pending"):
            if (normalise_text(str(row.get("category", ""))),
                    normalise_text(str(row.get("title", "")))) == wanted:
                raise ToolError(
                    "promise.add duplicates a pending promise",
                    "already_exists")
        saved = store.create_promise(
            user_id, args["category"], args["title"],
            consent=True, confirmed_at=now, now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": saved.get("id"),
            "category": saved.get("category"),
            "title": str(saved.get("title", ""))[:500],
            "status": saved.get("status"),
            "consent": bool(saved.get("consent")),
            "confirmed_at": saved.get("confirmed_at"),
            "created_at": saved.get("created_at"),
            "live": False, "external_delivery": False,
        }
    elif tool == "preference.delete":
        # Execution requires the review-pinned form: a bare proposal
        # never deletes, and a card pinned to an older value fails
        # closed if the preference changed (or vanished) after the
        # card instead of deleting the newer value. confirm=True is
        # safe here because execution only happens after exact-payload
        # approval, inside the approval transaction.
        if "expected_value" not in args:
            raise ToolError(
                "preference.delete needs review-pinned arguments",
                "not_reviewed")
        existing = [
            row for row in store.list_personal_preferences(user_id)
            if row.get("category") == args["category"]
            and row.get("key") == args["key"]
        ]
        if not existing:
            raise ToolError(
                "preference not found for this user", "not_found")
        if existing[0].get("value") != args["expected_value"]:
            raise ToolError(
                "preference changed since approval", "stale")
        deleted = store.delete_personal_preference(
            user_id, args["category"], args["key"], now, confirm=True,
            _manage_transaction=manage_transaction,
        )
        if not deleted:
            raise ToolError(
                "preference not found for this user", "not_found")
        result = {
            "category": args["category"], "key": args["key"],
            "deleted": True,
            "live": False, "external_delivery": False,
        }
    elif tool == "preference.set":
        # Consent-gated personal preference: execution only happens
        # after exact-payload approval, and that approval is the
        # explicit consent recorded with the row. A no-op (same value
        # already stored) fails closed here too, not only in review,
        # so a replayed card cannot silently re-confirm.
        if "expected_existing_value" not in args:
            raise ToolError(
                "preference.set needs the reviewed pinned form", "stale_pin")
        existing = [
            row for row in store.list_personal_preferences(user_id)
            if row.get("category") == args["category"]
            and row.get("key") == args["key"]
        ]
        current = existing[0].get("value") if existing else None
        if current != args["expected_existing_value"]:
            raise ToolError(
                "preference.set target changed after review", "stale_pin")
        if existing and existing[0].get("value") == args["value"]:
            raise ToolError(
                "preference.set changes nothing", "no_change")
        saved = store.set_personal_preference(
            user_id, args["category"], args["key"], args["value"],
            consent=True, confirmed_at=now, now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "category": saved.get("category"), "key": saved.get("key"),
            "value": str(saved.get("value", ""))[:500],
            "value_truncated": len(str(saved.get("value", ""))) > 500,
            "consent": bool(saved.get("consent")),
            "confirmed_at": saved.get("confirmed_at"),
            "replaced_existing": bool(existing),
            "live": False, "external_delivery": False,
        }
    elif tool == "memory.forget":
        # Preview first: missing/foreign key fails closed, and the
        # derivative count is reported. confirm=True is safe here
        # because execution only happens after exact-payload approval.
        try:
            preview = store.preview_memory_deletion(user_id, args["key"])
        except StoreError as exc:
            raise ToolError(
                "memory not found for this user", "not_found") from exc
        deleted = store.delete_memory(
            user_id, args["key"], now, confirm=True,
            _manage_transaction=manage_transaction,
        )
        if not deleted:
            raise ToolError("memory not found for this user", "not_found")
        result = {
            "memory_key": args["key"], "deleted": True,
            "derivative_count": preview.get("derivative_count", 0),
        }
    elif tool == "memory.review.resolve":
        # Execution requires the review-pinned form: a bare proposal
        # never guesses which link the user approved. Re-resolve so
        # a link already resolved (or changed) after the card fails
        # closed, and run inside the approval transaction.
        if "derivative_id" not in args:
            raise ToolError(
                "memory.review.resolve needs review-pinned arguments",
                "not_reviewed")
        row = resolve_memory_review_item(store, user_id, args)
        if row.get("id") != args["derivative_id"]:
            raise ToolError(
                "memory review item changed since approval", "stale")
        resolved = store.resolve_memory_review(
            user_id, args["derivative_id"], args["decision"], now,
            _manage_transaction=manage_transaction)
        result = {
            "key": resolved["memory_key"], "kind": resolved["kind"],
            "title": resolved["title"][:200],
            "status": resolved["status"],
            "decision": resolved["decision"],
            "live": False, "external_delivery": False,
        }
    elif tool == "brief.outbox.clear":
        # Execution requires the review-pinned count: a bare proposal
        # never clears a ledger whose size the user did not approve.
        # The store re-checks the count under its lock inside the
        # approval transaction, so a brief that arrived after the
        # card fails closed instead of being silently deleted.
        if "expected_count" not in args:
            raise ToolError(
                "brief.outbox.clear needs review-pinned arguments",
                "not_reviewed")
        cleared = store.clear_brief_outbox(
            user_id, now, expected_count=args["expected_count"],
            _manage_transaction=manage_transaction)
        result = {
            "cleared": cleared, "remaining": 0,
            "live": False, "external_delivery": False,
        }
    elif tool in {"task.delete", "goal.delete", "longtask.delete"}:
        # Execution requires the review-pinned form: a bare selector
        # never deletes. The row is re-resolved and its title/status
        # must still match what the card showed, so a rename or a
        # status change after the card fails closed instead of
        # deleting in an unapproved state. Deletion runs inside the
        # approval transaction and is not undoable.
        if "expected_title" not in args or "expected_status" not in args:
            raise ToolError(
                f"{tool} needs review-pinned arguments", "not_reviewed")
        if tool == "task.delete":
            if "expected_history_count" not in args:
                raise ToolError(
                    "task.delete needs review-pinned arguments",
                    "not_reviewed")
            row = resolve_deletable_task(store, user_id, args)
            delete = store.delete_task
        elif tool == "goal.delete":
            if ("expected_progress" not in args
                    or "expected_history_count" not in args):
                raise ToolError(
                    "goal.delete needs review-pinned arguments",
                    "not_reviewed")
            row = resolve_deletable_goal(store, user_id, args)
            delete = store.delete_goal
        else:
            row = resolve_deletable_longtask(store, user_id, args)
            delete = store.delete_long_task
        if (row.get("title") != args["expected_title"]
                or row.get("status") != args["expected_status"]):
            raise ToolError(
                f"{tool} target changed since approval", "stale_delete")
        extra: dict[str, Any] = {}
        if tool == "task.delete":
            summary = {
                "history_count": args["expected_history_count"],
                "history_latest_id": args["expected_history_latest_id"],
                "occurrence_counts": args["expected_occurrence_counts"],
            }
            try:
                deleted = delete(
                    user_id, row["id"], now=now,
                    _manage_transaction=manage_transaction,
                    expected_summary=summary)
            except Exception as exc:
                raise ToolError(
                    "task.delete history changed since approval",
                    "stale_delete") from exc
            extra = {
                "deleted_occurrence_counts":
                    dict(args["expected_occurrence_counts"]),
                "history_rows_kept": args["expected_history_count"] + 1,
            }
        elif tool == "goal.delete":
            try:
                history_count = len(store.list_goal_history(
                    user_id, row["id"]))
            except Exception as exc:
                # Row is already owner-resolved above, so the
                # store's no-history error means zero rows.
                if str(exc) != "goal history not found":
                    raise ToolError(
                        "goal.delete history unavailable",
                        "stale_delete") from exc
                history_count = 0
            if (row.get("progress") != args["expected_progress"]
                    or history_count != args["expected_history_count"]):
                raise ToolError(
                    "goal.delete target changed since approval",
                    "stale_delete")
            deleted = delete(user_id, row["id"], now=now,
                             _manage_transaction=manage_transaction)
            extra = {
                "progress": args["expected_progress"],
                "history_rows_kept": args["expected_history_count"],
            }
        else:
            deleted = delete(user_id, row["id"], now=now,
                             _manage_transaction=manage_transaction)
        if not deleted:
            raise ToolError(f"{tool} target not found", "not_found")
        result = {
            "deleted": True, "title": row["title"],
            "status": row["status"], "undoable": False,
            **extra,
            "live": False, "external_delivery": False,
        }
    elif tool == "people.update":
        if "expected_name" not in args:
            raise ToolError(
                "people.update needs review-pinned arguments",
                "not_reviewed")
        row = resolve_updatable_person(store, user_id, args["person_id"])
        if (row.get("name") != args["expected_name"] or sorted(
                row.get("aliases") or []) != sorted(
                args["expected_aliases"])):
            raise ToolError(
                "people.update target changed since approval",
                "stale_update")
        try:
            updated = store.update_person(
                user_id, row["id"], name=args.get("new_name"),
                aliases=args.get("aliases"), now=now,
                _manage_transaction=manage_transaction)
        except ProvenanceError as exc:
            raise ToolError(str(exc), exc.code) from exc
        result = {
            "id": updated["id"], "name": updated["name"],
            "aliases": updated["aliases"],
            "previous_name": row["name"],
            "memories_touched": False,
            "live": False, "external_delivery": False,
        }
    elif tool == "people.delete":
        if "expected_name" not in args:
            raise ToolError(
                "people.delete needs review-pinned arguments",
                "not_reviewed")
        row = resolve_deletable_person(store, user_id, args["person_id"])
        if (row.get("name") != args["expected_name"] or sorted(
                row.get("aliases") or []) != sorted(
                args["expected_aliases"])):
            raise ToolError(
                "people.delete target changed since approval",
                "stale_delete")
        try:
            deleted = store.delete_person(
                user_id, row["id"], now=now, confirm=True,
                _manage_transaction=manage_transaction)
        except ProvenanceError as exc:
            raise ToolError(str(exc), exc.code) from exc
        result = {
            "deleted": True, "name": row["name"],
            "alias_count": deleted.get("alias_count"),
            "undoable": False, "memories_touched": False,
            "live": False, "external_delivery": False,
        }
    elif tool == "calendar.update":
        # Execution requires the review-pinned form: a bare selector
        # never edits an event. The event is re-resolved and its
        # title/location/times must still match what the card showed,
        # so a rename, relocation, move, or cancellation after the
        # card fails closed (timezone included: the card shows local
        # labels, so a timezone-only change is still a state change);
        # a no-op edit also fails closed. Times,
        # timezone, description, status, and buffers are untouched,
        # and nothing is sent externally.
        if "expected_title" not in args or "expected_start_at" not in args:
            raise ToolError(
                "calendar.update needs review-pinned arguments",
                "not_reviewed")
        row = resolve_updatable_calendar_event(store, user_id, args, now)
        if (row.get("title") != args["expected_title"]
                or row.get("location") != args["expected_location"]
                or row.get("start_at") != args["expected_start_at"]
                or row.get("end_at") != args["expected_end_at"]
                or row.get("timezone") != args["expected_timezone"]):
            raise ToolError(
                "calendar.update target changed since approval",
                "stale_update")
        if (row.get("title") == args["new_title"]
                and row.get("location") == args["new_location"]):
            raise ToolError(
                "calendar.update would not change the event",
                "no_change")
        try:
            updated = store.update_calendar_event(
                user_id, row["id"],
                {"title": args["new_title"],
                 "location": args["new_location"]},
                now, _manage_transaction=manage_transaction)
        except CalendarError as exc:
            raise ToolError(str(exc), exc.code) from exc
        item = updated["item"]
        result = {
            "item": {
                "title": item["title"][:200],
                "start_at": item["start_at"], "end_at": item["end_at"],
                "start_local": item["start_local"],
                "end_local": item["end_local"],
                "timezone": item["timezone"],
                "location": item["location"][:200],
                "status": item["status"],
            },
            "previous_title": args["expected_title"][:200],
            "previous_location": args["expected_location"][:200],
            "live": False,
            "external_action": False,
        }
    elif tool == "calendar.reschedule":
        # Execution requires the review-pinned form: a bare selector
        # never moves an event. The event is re-resolved and its
        # title/current times must still match what the card showed,
        # so a rename or move after the card fails closed; a no-op
        # move and a conflict with another confirmed event (conflict
        # confirmation stays off) also fail closed instead of
        # double-booking behind the approval card. Title, location,
        # description, status, and buffers are untouched, and
        # nothing is sent externally.
        if "expected_title" not in args or "expected_start_at" not in args:
            raise ToolError(
                "calendar.reschedule needs review-pinned arguments",
                "not_reviewed")
        row = resolve_reschedulable_calendar_event(store, user_id, args, now)
        if (row.get("title") != args["expected_title"]
                or row.get("start_at") != args["expected_start_at"]
                or row.get("end_at") != args["expected_end_at"]
                or row.get("timezone") != args["expected_timezone"]):
            raise ToolError(
                "calendar.reschedule target changed since approval",
                "stale_reschedule")
        if (row.get("start_at") == args["new_start_at"]
                and row.get("end_at") == args["new_end_at"]
                and row.get("timezone") == args["timezone"]):
            raise ToolError(
                "calendar.reschedule would not change the event",
                "no_change")
        try:
            updated = store.update_calendar_event(
                user_id, row["id"],
                {"start_at": args["new_start_at"],
                 "end_at": args["new_end_at"],
                 "timezone": args["timezone"]},
                now, _manage_transaction=manage_transaction)
        except CalendarError as exc:
            raise ToolError(str(exc), exc.code) from exc
        item = updated["item"]
        result = {
            "item": {
                "title": item["title"][:200],
                "start_at": item["start_at"], "end_at": item["end_at"],
                "start_local": item["start_local"],
                "end_local": item["end_local"],
                "timezone": item["timezone"],
                "location": item["location"][:200],
                "status": item["status"],
            },
            "previous_start_at": args["expected_start_at"],
            "previous_end_at": args["expected_end_at"],
            "conflicts": [],
            "live": False,
            "external_action": False,
        }
    elif tool == "calendar.cancel":
        # Execution requires the review-pinned form: a bare selector
        # never cancels. The event is re-resolved and its title/start
        # must still match what the card showed, so a rename or move
        # after the card fails closed. Cancellation is a status
        # change, not a deletion, and nothing is sent externally.
        if "expected_title" not in args or "expected_start_at" not in args:
            raise ToolError(
                "calendar.cancel needs review-pinned arguments",
                "not_reviewed")
        row = resolve_cancellable_calendar_event(store, user_id, args, now)
        if (row.get("title") != args["expected_title"]
                or row.get("start_at") != args["expected_start_at"]):
            raise ToolError(
                "calendar.cancel target changed since approval",
                "stale_cancel")
        try:
            updated = store.update_calendar_event(
                user_id, row["id"], {"status": "cancelled"}, now,
                _manage_transaction=manage_transaction)
        except CalendarError as exc:
            raise ToolError(str(exc), exc.code) from exc
        item = updated["item"]
        result = {
            "item": {
                "title": item["title"][:200],
                "start_at": item["start_at"], "end_at": item["end_at"],
                "start_local": item["start_local"],
                "end_local": item["end_local"],
                "timezone": item["timezone"],
                "location": item["location"][:200],
                "status": item["status"],
            },
            "deleted": False,
            "live": False,
            "external_action": False,
        }
    elif tool == "notification.read_all":
        # Execution requires the review-pinned unread count: a bare
        # proposal never marks an inbox whose size the user did not
        # approve. The store re-checks under its lock inside the
        # approval transaction, so a notification that arrived (or
        # was read) after the card fails closed. Snoozed stays.
        if "expected_count" not in args:
            raise ToolError(
                "notification.read_all needs review-pinned arguments",
                "not_reviewed")
        marked = store.mark_all_notifications_read(
            user_id, now, expected_count=args["expected_count"],
            _manage_transaction=manage_transaction)
        result = {
            "marked_read": marked, "unread_remaining": 0,
            "live": False, "external_delivery": False,
        }
    elif tool == "file.retention.set":
        # Execution requires the review-pinned expectation: a bare
        # proposal never changes retention, and a state change
        # after the card fails closed instead of overwriting a
        # newer choice. The approval card itself is the explicit
        # confirmation the store requires; the source file is
        # never deleted and nothing is sent anywhere.
        if "expected_retain" not in args:
            raise ToolError(
                "file.retention.set needs review-pinned arguments",
                "not_reviewed")
        current = resolve_file_retention_target(
            store, user_id, {"file_id": args["file_id"]})
        if current["expected_retain"] != args["expected_retain"] or (
                args["expected_retain"] and current[
                    "expected_expires_at"]
                != args["expected_expires_at"]):
            raise ToolError(
                "file retention changed after review", "stale")
        if not args["retain"] and not args["expected_retain"]:
            raise ToolError(
                "file.retention.set changes nothing", "invalid_state")
        try:
            updated = store.set_file_retention(
                user_id, args["file_id"], args["retain"],
                args["retention_seconds"], now=now, confirm=True,
                _manage_transaction=manage_transaction)
        except Exception as exc:
            raise ToolError(
                f"file.retention.set failed: {exc}",
                getattr(exc, "code", "invalid_state")) from exc
        if updated is None:
            raise ToolError("file not found for this user", "not_found")
        result = {
            "id": updated["id"], "name": updated.get("name"),
            "retain_extracted_text": bool(
                updated.get("retain_extracted_text")),
            "retention_expires_at": updated.get("retention_expires_at"),
            "source_file_deleted": False,
            "live": False, "external_delivery": False,
        }
    elif tool == "conversation.clear":
        # Execution requires the review-pinned count: a bare proposal
        # never wipes a history whose size the user did not approve.
        # The store re-checks the count under its lock inside the
        # approval transaction, so a turn saved after the card fails
        # closed instead of being silently deleted. The opt-in
        # preferences themselves stay exactly as they were.
        if "expected_count" not in args:
            raise ToolError(
                "conversation.clear needs review-pinned arguments",
                "not_reviewed")
        cleared = store.clear_conversation(
            user_id, now, expected_count=args["expected_count"],
            _manage_transaction=manage_transaction)
        result = {
            "cleared_turns": cleared, "stored_turns": 0,
            "live": False, "external_delivery": False,
        }
    elif tool in {"notification.snooze", "notification.read",
                  "notification.unsnooze", "notification.unread"}:
        # Re-resolve at execution: state may have changed after the
        # approval card, and a stale transition must fail closed.
        if tool == "notification.snooze":
            row = resolve_snoozable_notification(store, user_id, args)
            updated = store.snooze_notification(
                user_id, row["id"], args["minutes"], now=now,
                _manage_transaction=manage_transaction,
            )
        elif tool == "notification.unsnooze":
            row = resolve_snoozed_notification(store, user_id, args)
            updated = store.unsnooze_notification(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        elif tool == "notification.unread":
            row = resolve_read_notification(store, user_id, args)
            updated = store.mark_notification_unread(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        else:
            row = resolve_unread_notification(store, user_id, args)
            updated = store.mark_notification_read(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        result = {
            "id": updated["id"], "title": updated["title"],
            "status": updated["status"], "due_at": updated["due_at"],
            "snoozed_until": updated.get("snoozed_until"),
        }
    elif tool == "longtask.create":
        # Pending only: approval creates the plan, it never starts or
        # advances it. _manage_transaction keeps creation atomic with
        # approval consumption; the projection omits the step texts.
        created = store.create_long_task(
            user_id, args["title"], args["steps"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": created["id"], "title": created["title"],
            "status": created["status"],
            "current_step": created.get("current_step", 0),
            "total_steps": created.get(
                "total_steps", len(created.get("steps", []))),
            "progress": created.get("progress", 0),
        }
    elif tool == "longtask.rename":
        # Re-resolve at execution; an already-equal title fails
        # closed instead of writing history for a change that is
        # not one. Steps/status/progress stay untouched.
        row = resolve_renameable_longtask(store, user_id, args)
        if row.get("title") == args["new_title"]:
            raise ToolError("longtask.rename is unchanged", "no_change")
        updated = store.rename_long_task(
            user_id, row["id"], args["new_title"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": updated["id"], "title": updated["title"],
            "status": updated["status"],
            "current_step": updated.get("current_step", 0),
            "total_steps": updated.get("total_steps", 0),
            "progress": updated.get("progress", 0),
        }
    elif tool == "longtask.step_add":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned step count, so it can never append to a plan
        # that changed after the card. Re-resolving fails a stale
        # card closed when the task finished meanwhile; the store
        # re-checks the pinned count under its lock. Appending never
        # starts or runs the new step.
        if "longtask_id" not in args \
                or "expected_total_steps" not in args:
            raise ToolError(
                "longtask.step_add needs a review-pinned longtask_id "
                "and expected_total_steps", "invalid_state")
        row = resolve_step_addable_longtask(store, user_id, args)
        updated = store.add_long_task_step(
            user_id, row["id"], args["step"], now=now,
            expected_total_steps=args["expected_total_steps"],
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": updated["id"], "title": updated["title"],
            "status": updated["status"],
            "current_step": updated.get("current_step", 0),
            "total_steps": updated.get("total_steps", 0),
            "progress": updated.get("progress", 0),
            "added_step": args["step"],
            "step_index": args["expected_total_steps"],
        }
    elif tool == "longtask.step_remove":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned index/count, so it can never remove a step
        # from a plan that changed after the card. Re-resolving
        # fails a stale card closed; the store re-checks index,
        # text, count and attached tools under its lock.
        if "longtask_id" not in args or "step_index" not in args \
                or "expected_total_steps" not in args:
            raise ToolError(
                "longtask.step_remove needs a review-pinned "
                "longtask_id, step_index and expected_total_steps",
                "invalid_state")
        row, index = resolve_step_removable_longtask(
            store, user_id, args, args["step"])
        if index != args["step_index"] \
                or len(row.get("steps") or []) \
                != args["expected_total_steps"]:
            raise ToolError(
                "longtask.step_remove plan changed after approval",
                "conflict")
        updated = store.remove_long_task_step(
            user_id, row["id"], args["step_index"], args["step"],
            now=now, expected_total_steps=args["expected_total_steps"],
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": updated["id"], "title": updated["title"],
            "status": updated["status"],
            "current_step": updated.get("current_step", 0),
            "total_steps": updated.get("total_steps", 0),
            "progress": updated.get("progress", 0),
            "removed_step": args["step"],
            "step_index": args["step_index"],
        }
    elif tool in {"longtask.pause", "longtask.resume", "longtask.cancel"}:
        # Re-resolve at execution: state may have changed after the
        # approval card, and a stale transition must fail closed.
        # Status only -- the model never advances or runs steps here.
        if tool == "longtask.pause":
            row = resolve_pausable_longtask(store, user_id, args)
            updated = store.pause_long_task(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        elif tool == "longtask.resume":
            row = resolve_resumable_longtask(store, user_id, args)
            updated = store.start_long_task(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        else:
            row = resolve_cancellable_longtask(store, user_id, args)
            updated = store.cancel_long_task(
                user_id, row["id"], now=now,
                _manage_transaction=manage_transaction,
            )
        result = {
            "id": updated["id"], "title": updated["title"],
            "status": updated["status"],
            "current_step": updated.get("current_step", 0),
            "total_steps": updated.get("total_steps", 0),
            "progress": updated.get("progress", 0),
        }
    elif tool == "longtask.advance":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned step, so it can never guess which step the
        # card approved. Re-resolving fails a stale card closed when
        # the task paused/completed or already advanced past the
        # pinned step. One step only; an attached allowlisted
        # read-only tool runs inside the same transaction, a bare
        # text step stays an explicit simulation.
        if "step_index" not in args:
            raise ToolError(
                "longtask.advance needs a review-pinned step_index",
                "invalid_state")
        row = resolve_advanceable_longtask(store, user_id, args)
        if int(row.get("current_step", -1)) != args["step_index"]:
            raise ToolError(
                "longtask.advance step changed after the approval card",
                "invalid_state")
        advanced = store.advance_long_task(
            user_id, row["id"], now=now,
            expected_step_index=args["step_index"],
            _manage_transaction=manage_transaction,
        )
        task = advanced.get("task") or {}
        tool_result = advanced.get("tool_result")
        result = {
            "id": task.get("id"), "title": task.get("title"),
            "status": task.get("status"),
            "current_step": task.get("current_step", 0),
            "total_steps": task.get("total_steps", 0),
            "progress": task.get("progress", 0),
            "step_index": advanced.get("step_index", args["step_index"]),
            "step_title": advanced.get("step_title"),
            "applied": bool(advanced.get("applied")),
            "simulation": bool(advanced.get("simulation")),
            "executed": bool(advanced.get("executed")),
            "tool": advanced.get("tool"),
            "live": False,
            "external_action": False,
        }
        if tool_result is not None:
            if len(canonical_json(tool_result).encode("utf-8")) <= 4000:
                result["tool_result"] = tool_result
            else:
                result["tool_result_truncated"] = True
    elif tool == "longtask.attach":
        # Execution requires the review-pinned form (exact id + step);
        # a bare selector/title proposal can never guess which step
        # the card approved. Re-resolving and re-validating the step
        # fails a stale card closed when the task finished, the step
        # already ran, or another tool was attached meanwhile. The
        # attached read-only tool is only recorded here; it runs
        # later, when that step advances.
        if "longtask_id" not in args or "step_index" not in args:
            raise ToolError(
                "longtask.attach needs a review-pinned longtask_id "
                "and step_index", "invalid_state")
        row = resolve_attachable_longtask(store, user_id, args)
        step_title = validate_attach_step(
            store, user_id, row, args["step_index"])
        attached = store.attach_long_task_tool(
            user_id, row["id"], args["step_index"], args["attach_tool"],
            args["attach_arguments"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "id": row["id"], "title": row["title"],
            "status": row["status"],
            "step_index": args["step_index"],
            "step_title": step_title,
            "attached_tool": attached.get("tool", args["attach_tool"]),
            "attachment_status": attached.get("status", "pending"),
            "executed": False,
            "live": False,
            "external_action": False,
        }
    elif tool == "task.undo":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned change, so it can never guess what to undo.
        if "history_id" not in args:
            raise ToolError(
                "task.undo needs a review-pinned history_id", "no_undo")
        undone = store.undo_task(
            user_id, args["task_id"], now=now,
            expected_history_id=args["history_id"],
            allowed_actions=set(UNDOABLE_TASK_ACTIONS),
            _manage_transaction=manage_transaction,
        )
        item = undone.get("item") or {}
        result = {
            "id": item.get("id"), "title": item.get("title"),
            "status": item.get("status"), "due_at": item.get("due_at"),
            "undone": True, "undone_action": undone.get("action"),
        }
    elif tool == "goal.undo":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned change, so it can never guess what to undo.
        if "history_id" not in args:
            raise ToolError(
                "goal.undo needs a review-pinned history_id", "no_undo")
        undone = store.undo_goal(
            user_id, args["goal_id"], now=now,
            expected_history_id=args["history_id"],
            _manage_transaction=manage_transaction,
        )
        item = undone.get("item") or {}
        result = {
            "id": item.get("id"), "title": item.get("title"),
            "status": item.get("status"),
            "progress": item.get("progress"),
            "target_at": item.get("target_at"),
            "undone": True, "undone_action": undone.get("action"),
        }
    elif tool == "longtask.undo":
        # Execution requires the review-pinned form: a bare selector
        # has no pinned change, so it can never guess what to undo.
        if "history_id" not in args:
            raise ToolError(
                "longtask.undo needs a review-pinned history_id",
                "no_undo")
        undone = store.undo_long_task(
            user_id, args["longtask_id"], now=now,
            expected_history_id=args["history_id"],
            _manage_transaction=manage_transaction,
        )
        item = undone.get("item") or {}
        result = {
            "id": item.get("id"), "title": item.get("title"),
            "status": item.get("status"),
            "current_step": item.get("current_step", 0),
            "total_steps": item.get("total_steps", 0),
            "progress": item.get("progress", 0),
            "undone": True, "undone_action": undone.get("action"),
        }
    elif tool == "memory.undo":
        if "history_id" not in args:
            raise ToolError(
                "memory.undo needs a review-pinned history_id", "no_undo")
        undone = store.undo_memory(
            user_id, args["history_id"], now=now,
            expected_key=args["key"],
            _manage_transaction=manage_transaction,
        )
        memory = undone.get("memory") or {}
        result = {
            "memory_key": memory.get("memory_key", args["key"]),
            "value": memory.get("value"),
            "undone": True,
        }
    elif tool == "brief.schedule.set":
        # Execution requires the review-pinned form (exact interval);
        # a bare {enabled} proposal can never guess the interval.
        if "interval_minutes" not in args:
            raise ToolError(
                "brief.schedule.set needs a review-pinned interval_minutes",
                "no_change")
        current = store.get_brief_schedule(user_id)
        if bool(current.get("enabled")) == args["enabled"] and \
                current.get("interval_minutes") == args["interval_minutes"]:
            raise ToolError("brief.schedule.set changes nothing", "no_change")
        if args["enabled"]:
            # First brief lands one interval after enabling, never
            # immediately; shortening the interval while enabled may
            # pull next_at earlier but never into the past.
            horizon = now + args["interval_minutes"] * 60
            existing_next = current.get("next_at")
            if current.get("enabled") and isinstance(
                    existing_next, (int, float)) and existing_next > now:
                next_at = min(float(existing_next), horizon)
            else:
                next_at = horizon
        else:
            next_at = current.get("next_at")
        updated = store.set_brief_schedule(
            user_id, args["enabled"], args["interval_minutes"],
            next_at=next_at, now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "enabled": bool(updated.get("enabled")),
            "interval_minutes": updated.get("interval_minutes"),
            "next_at": updated.get("next_at"),
            "updated_at": updated.get("updated_at"),
            "live": False,
            "external_delivery": False,
        }
    elif tool == "notification.preferences.set":
        # Execution requires the review-pinned full state; a partial
        # proposal can never guess the unstated fields.
        pinned = {"quiet_enabled", "quiet_start", "quiet_end", "timezone"}
        if set(args) != pinned:
            raise ToolError(
                "notification.preferences.set needs review-pinned "
                "quiet_enabled, quiet_start, quiet_end and timezone",
                "no_change")
        current = store.get_notification_preferences(user_id)
        if bool(current.get("quiet_enabled")) == args["quiet_enabled"] \
                and current.get("quiet_start") == args["quiet_start"] \
                and current.get("quiet_end") == args["quiet_end"] \
                and current.get("timezone") == args["timezone"]:
            raise ToolError(
                "notification.preferences.set changes nothing", "no_change")
        updated = store.update_notification_preferences(
            user_id, args["timezone"], args["quiet_enabled"],
            args["quiet_start"], args["quiet_end"], now=now,
            _manage_transaction=manage_transaction,
        )
        result = {
            "timezone": updated.get("timezone"),
            "quiet_enabled": bool(updated.get("quiet_enabled")),
            "quiet_start": updated.get("quiet_start"),
            "quiet_end": updated.get("quiet_end"),
            "updated_at": updated.get("updated_at"),
            "live": False,
            "external_delivery": False,
        }
    elif tool == "notification.type.set":
        # Execution requires the review-pinned target plus expected
        # current state; a bare proposal can never guess unstated
        # fields, and a card approved against an older state fails
        # closed instead of overwriting a newer change.
        fields = ("enabled", "digest_after_minutes", "frequency_cap",
                  "window_minutes")
        pinned = {"kind", *fields, *("expected_" + f for f in fields)}
        if set(args) != pinned:
            raise ToolError(
                "notification.type.set needs review-pinned kind, target "
                "and expected current controls", "no_change")
        current = store.get_notification_type_preference(
            user_id, args["kind"])
        if any(bool(current[f]) != args["expected_" + f] if f == "enabled"
               else current[f] != args["expected_" + f] for f in fields):
            raise ToolError(
                "notification.type.set current controls changed since "
                "review", "no_change")
        if all(bool(current[f]) == args[f] if f == "enabled"
               else current[f] == args[f] for f in fields):
            raise ToolError(
                "notification.type.set changes nothing", "no_change")
        updated = store.update_notification_type_preference(
            user_id, args["kind"], args["enabled"],
            digest_after_minutes=args["digest_after_minutes"],
            frequency_cap=args["frequency_cap"],
            window_minutes=args["window_minutes"], now=now,
            _manage_transaction=manage_transaction)
        result = {
            "kind": updated.get("kind"),
            "enabled": bool(updated.get("enabled")),
            "channel": updated.get("channel"),
            "digest_after_minutes": updated.get("digest_after_minutes"),
            "frequency_cap": updated.get("frequency_cap"),
            "window_minutes": updated.get("window_minutes"),
            "updated_at": updated.get("updated_at"),
            "live": False,
            "external_delivery": False,
        }
    elif tool == "conversation.preferences.set":
        # Execution requires the review-pinned full state; a partial
        # proposal can never guess the unstated fields, and clearing
        # stored history only happens when the pinned payload says so
        # explicitly. A stale card that now changes nothing (same
        # preferences and nothing left to clear) fails closed.
        pinned = {"enabled", "max_turns", "clear_history"}
        if set(args) != pinned:
            raise ToolError(
                "conversation.preferences.set needs review-pinned "
                "enabled, max_turns and clear_history",
                "no_change")
        current = store.get_conversation_preferences(user_id)
        stored = store.count_conversation_turns(user_id)
        if bool(current.get("enabled")) == args["enabled"] \
                and current.get("max_turns") == args["max_turns"] \
                and not (args["clear_history"] and stored > 0):
            raise ToolError(
                "conversation.preferences.set changes nothing",
                "no_change")
        updated = store.set_conversation_preferences(
            user_id, args["enabled"], args["max_turns"], now=now,
            clear=args["clear_history"],
            _manage_transaction=manage_transaction,
        )
        result = {
            "enabled": bool(updated.get("enabled")),
            "max_turns": updated.get("max_turns"),
            "cleared_turns": stored if args["clear_history"] else 0,
            "stored_turns": store.count_conversation_turns(user_id),
            "updated_at": updated.get("updated_at"),
            "live": False,
            "external_delivery": False,
        }
    elif tool in {"occurrence.complete", "occurrence.cancel",
                  "occurrence.reschedule"}:
        # Execution requires the review-pinned form: a bare selector
        # has no pinned occurrence, so it can never guess which one.
        # Re-resolving also fails a stale card closed (occurrence
        # resolved/moved, series ended, or date now conflicting).
        if "occurrence_key" not in args:
            raise ToolError(
                f"{tool} needs a review-pinned occurrence_key", "not_found")
        resolved = resolve_occurrence_target(store, user_id, args)
        task_id = resolved["task"]["id"]
        occurrence_key = resolved["occurrence"]["occurrence_key"]
        if tool == "occurrence.complete":
            updated = store.complete_occurrence(
                user_id, task_id, occurrence_key, now=now,
                _manage_transaction=manage_transaction)
        elif tool == "occurrence.cancel":
            updated = store.cancel_occurrence(
                user_id, task_id, occurrence_key, now=now,
                _manage_transaction=manage_transaction)
        else:
            updated = store.reschedule_occurrence(
                user_id, task_id, occurrence_key, args["new_due_at"],
                now=now, _manage_transaction=manage_transaction)
        task = updated.get("task") or {}
        occurrence = updated.get("occurrence") or {}
        result = {
            "task": {
                "id": task.get("id"), "title": task.get("title"),
                "status": task.get("status"), "due_at": task.get("due_at"),
                "recurrence": task.get("recurrence"),
            },
            "occurrence": {
                "due_at": occurrence.get("due_at"),
                "status": occurrence.get("status"),
                "completed_at": occurrence.get("completed_at"),
            },
            "series_preserved": bool(updated.get("series_preserved")),
        }
    elif tool == "memory.correct":
        # patch_memory fails closed when the key does not exist, so a
        # correction can never silently create a new memory; prior value
        # stays in memory_history and derivatives are flagged for review.
        result = store.patch_memory(
            user_id, args["key"], {"value": args["value"]}, now,
            _manage_transaction=manage_transaction,
        )
    else:  # pragma: no cover - normalized catalog prevents this branch
        raise ToolError("unknown local tool", "unknown_tool")
    envelope = {
        "tool": tool,
        "mode": "local",
        "live": False,
        "data_only": True,
        "external_action": False,
        "result": result,
    }
    if len(canonical_json(envelope).encode("utf-8")) > MAX_TOOL_RESULT_BYTES:
        raise ToolError("local tool result exceeds the safety bound", "result_too_large")
    return envelope


__all__ = [
    "BRIEF_INTERVAL_OPTIONS", "OPEN_TASK_STATUSES", "READ_ONLY_TOOLS",
    "TOOL_DEFINITIONS",
    "WRITE_TOOLS", "ToolError", "execute_local_tool", "normalize_tool_call",
    "resolve_active_goal", "resolve_advanceable_longtask",
    "resolve_attachable_longtask", "validate_attach_step",
    "resolve_archivable_goal", "resolve_deletable_goal",
    "resolve_deletable_person", "resolve_deletable_task",
    "resolve_any_longtask", "resolve_cancellable_longtask",
    "resolve_open_task",
    "resolve_pausable_longtask", "resolve_reopenable_goal",
    "resolve_resumable_longtask",
    "resolve_reopenable_task", "resolve_snoozable_notification",
    "resolve_undoable_goal", "resolve_undoable_memory",
    "resolve_undoable_task",
    "resolve_unread_notification", "resolve_snoozed_notification", "resolve_read_notification",
    "resolve_updatable_person", "tool_catalog",
]
