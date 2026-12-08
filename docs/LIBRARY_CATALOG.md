# فهرس المكتبات: 250 مكتبة (50 من كل مصدر)

تم التحقق من كل سطر مباشرة من سجل مصدره بتاريخ 8 كانون الأول 2026 (PyPI وnpm وHugging Face وGitLab عبر واجهاتها، وGitHub عبر ungh.cc لأن واجهة GitHub الرسمية محدودة بلا توكن). مرشح فشل التحقق أو ظهر أنه منقول أو مؤرشف أُسقط وحلّ محله التالي. الأداة: catalog/build_catalog.py (تُعاد عند الطلب).

## كيف تُقرأ الأنواع

- **حزمة صندوق**: تعمل داخل صندوق E2B للمهارات المبنية وللمحرك البرمجي، لا داخل التطبيق. الصندوق بلا إنترنت، فالحزمة لازم تكون جاهزة في قالب الصندوق أو ضمن قائمة مسموحة.
- **اعتمادية بوت**: تُضاف إلى requirements وتعمل في التطبيق على Railway.
- **أداة ملفوفة**: برنامج أو خدمة نستدعيها خلف سجل الأدوات (سطر أوامر داخل الصندوق أو API)، وليست مكتبة نستوردها.
- **نموذج/بيانات** (Hugging Face): نموذج يُستعمل عبر واجهة استدلال أو داخل الصندوق إن كان صغيرا، أو مجموعة بيانات للتقييم.

## ملاحظات صدق قبل الأرقام

1. **250 مكتبة لا تعني 250 دمجا عميقا.** الأغلبية حزم صندوق: تُضاف لقائمة مسموحة وتُختبر بفحص صغير داخل الصندوق، وهذا ما أعنيه بـ«دمج» لها. الدمج العميق (كود عندنا) فقط لعدد قليل: smolagents وgithubkit وbandit وtree-sitter وbrowser-use وe2b-desktop.
2. **GitLab هو الأضعف كمصدر مكتبات.** أعلى مشاريعه نجوما أنظمة وأدوات (لينكس، ألعاب، تطبيقات أندرويد، GitLab نفسه). أخذتُ أفضل 50 مفيدة فعلا، لكن أغلبها برامج C/C++ تُستدعى كأدوات ملفوفة، وعدد منها (فيزياء ذرية، محاكاة شبكات) نادر الفائدة لبوتك. الأرقام تحققت لكن الفائدة للمستخدم أقل من PyPI.
3. **التراخيص:** معلَّمة بجانب كل سطر. نماذج مثل NLLB وMusicGen وXTTS وRMBG غير تجارية: مسموحة لاستعمالك الشخصي وأصدقائك، لا لمنتج تجاري. AGPL (pymupdf وultralytics وfirecrawl) يفرض فتح الشيفرة إن قدمناها كخدمة لآخرين.
4. **حدود التشغيل:** نماذج Hugging Face الكبيرة (Qwen3-Coder 30B وSDXL وغيرها) تحتاج GPU، فتُستعمل عبر واجهة استدلال فقط وليس على Railway. الطبقة المجانية لـ E2B: رصيد 100$ لمرة واحدة، جلسة حتى ساعة. لا أعد بشيء يتجاوزها.
5. **العدّ 50 لكل مصدر محقق**، لكن هذا لا يعني أنها كلها الأفضل في فئتها: اخترتُ بالتوازن بين الفئات التي طلبتها (بيانات، ويب، مستندات، صور، وسائط، علوم، أتمتة، NLP) لا بترتيب الشعبية فقط.

## توزيع الفئات على المصادر

| الفئة | PyPI | npm | GitHub | GitLab | Hugging Face | المجموع |
|---|---|---|---|---|---|---|
| بيانات | 8 | 5 | 6 | 3 | 1 | 23 |
| مستندات | 8 | 10 | 5 | 4 | 3 | 30 |
| صور | 5 | 3 | 5 | 4 | 9 | 26 |
| وسائط | 6 | 2 | 7 | 3 | 8 | 26 |
| ويب | 5 | 11 | 2 | 1 | 0 | 19 |
| NLP | 8 | 1 | 3 | 0 | 24 | 36 |
| علوم | 4 | 1 | 0 | 8 | 1 | 14 |
| أتمتة | 2 | 2 | 4 | 10 | 0 | 18 |
| وكلاء | 2 | 0 | 6 | 0 | 0 | 8 |
| أمان | 1 | 0 | 3 | 7 | 1 | 12 |
| برمجة | 1 | 7 | 8 | 3 | 3 | 22 |
| أدوات | 0 | 8 | 1 | 7 | 0 | 16 |

## خطة الدفعات (كل دفعة: دمج، اختبارات، نشر، تقرير بالمنجز فقط)

| الدفعة | المحتوى | ما يعنيه الدمج |
|---|---|---|
| 1 | smolagents وgithubkit وbandit وtree-sitter-language-pack | كود في التطبيق: محرك برمجة، Auto-PR، فحص أمني، تحقق صياغي |
| 2 | بيانات وتحليل | قائمة مسموحة وقالب صندوق وفحص تشغيل لكل حزمة |
| 3 | مستندات | نفسه، مع ملفات اختبار حقيقية (PDF وWord وExcel) |
| 4 | صور وOCR | نفسه، مع صور اختبار عربية |
| 5 | وسائط (صوت وفيديو) | نفسه، مع تسجيلات اختبار |
| 6 | ويب وزحف | نفسه (ويب مفتوح يحتاج قواعد أمان: المحتوى بيانات لا أوامر) |
| 7 | NLP والنماذج | قائمة مسموحة ونماذج عبر واجهة الاستدلال |
| 8 | علوم ورياضيات | نفسه |
| 9 | أتمتة وتشغيل المواقع | browser-use وe2b-desktop مع قواعد الموافقة |
| 10 | أدوات المطوّر والأمان والمتبقي | نفسه |

## PyPI (50)

| # | المكتبة | الفئة | النوع | لماذا | الحجم | الترخيص | الإحصاء | دفعة |
|---|---|---|---|---|---|---|---|---|
| 1 | [bandit](https://pypi.org/project/bandit/) 1.9.4 | أمان | اعتمادية بوت | فحص أمني للكود المولَّد قبل الاعتماد | 0.1 MB | Apache-2.0 | #658 | 1 |
| 2 | [tree-sitter-language-pack](https://pypi.org/project/tree-sitter-language-pack/) 2.0.0 | برمجة | اعتمادية بوت | تحليل صياغي لنحو 160 لغة | 2.5 MB | MIT | #1653 | 1 |
| 3 | [githubkit](https://pypi.org/project/githubkit/) 0.17.1 | وكلاء | اعتمادية بوت | عميل GitHub typed لبند Auto-PR | 44 KB | MIT | #4456 | 1 |
| 4 | [smolagents](https://pypi.org/project/smolagents/) 1.26.0 | وكلاء | اعتمادية بوت | وكيل برمجة CodeAct: يخطط ويكتب ويشغّل ويكمل | 0.2 MB | غير مؤكد | #5031 | 1 |
| 5 | [duckdb](https://pypi.org/project/duckdb/) 2.0.1 | بيانات | حزمة صندوق | SQL تحليلي على CSV وParquet بلا خادم | 15.8 MB | MIT License | #317 | 2 |
| 6 | [matplotlib](https://pypi.org/project/matplotlib/) 3.11.2 | بيانات | حزمة صندوق | رسوم بيانية ثابتة | 9.0 MB | Python Software Foundation License | #170 | 2 |
| 7 | [numpy](https://pypi.org/project/numpy/) 2.5.5 | بيانات | حزمة صندوق | حساب عددي أساسي | 5.5 MB | BSD-3-Clause AND 0BSD AND MIT  | #18 | 2 |
| 8 | [pandas](https://pypi.org/project/pandas/) 3.1.2 | بيانات | حزمة صندوق | جداول وتحليل بيانات | 8.1 MB | BSD-3-Clause | #40 | 2 |
| 9 | [plotly](https://pypi.org/project/plotly/) 7.2.0 | بيانات | حزمة صندوق | رسوم تفاعلية تُصدَّر صورا | 9.7 MB | MIT | #416 | 2 |
| 10 | [polars](https://pypi.org/project/polars/) 2.2.0 | بيانات | حزمة صندوق | جداول أسرع وأخف ذاكرة من pandas | 1.0 MB | MIT License | #383 | 2 |
| 11 | [scikit-learn](https://pypi.org/project/scikit-learn/) 1.9.1 | بيانات | حزمة صندوق | تعلم آلة كلاسيكي وتجميع وتنبؤ | 7.9 MB | BSD-3-Clause | #158 | 2 |
| 12 | [seaborn](https://pypi.org/project/seaborn/) 0.13.2 | بيانات | حزمة صندوق | رسوم إحصائية جميلة بسطر | 0.3 MB | BSD License | #654 | 2 |
| 13 | [markitdown](https://pypi.org/project/markitdown/) 0.1.10 | مستندات | حزمة صندوق | أي ملف إلى Markdown (Microsoft) | 0.1 MB | MIT | #794 | 3 |
| 14 | [openpyxl](https://pypi.org/project/openpyxl/) 3.1.5 | مستندات | اعتمادية بوت | إنشاء وقراءة Excel | 0.3 MB | MIT | #101 | 3 |
| 15 | [pdfplumber](https://pypi.org/project/pdfplumber/) 0.11.11 | مستندات | حزمة صندوق | استخراج جداول من PDF | 60 KB | MIT License | #376 | 3 |
| 16 | [pymupdf](https://pypi.org/project/pymupdf/) 2.2 | مستندات | حزمة صندوق | استخراج نص وصور من PDF بسرعة | 63.1 MB | Dual Licensed - GNU AFFERO GPL (copyleft) | #181 | 3 |
| 17 | [pypdf](https://pypi.org/project/pypdf/) 7.3.0 | مستندات | اعتمادية بوت | قراءة PDF ودمجه وتقسيمه | 0.4 MB | BSD-3-Clause | #162 | 3 |
| 18 | [python-docx](https://pypi.org/project/python-docx/) 1.2.0 | مستندات | اعتمادية بوت | إنشاء وقراءة Word | 0.3 MB | MIT | #235 | 3 |
| 19 | [python-pptx](https://pypi.org/project/python-pptx/) 1.0.2 | مستندات | حزمة صندوق | إنشاء عروض PowerPoint | 0.5 MB | MIT | #257 | 3 |
| 20 | [reportlab](https://pypi.org/project/reportlab/) 5.1.3 | مستندات | حزمة صندوق | توليد PDF من الكود | 2.0 MB | BSD License | #292 | 3 |
| 21 | [easyocr](https://pypi.org/project/easyocr/) 1.7.2 | صور | حزمة صندوق | OCR بأكثر من 80 لغة | 2.9 MB | Apache License 2.0 | #3022 | 4 |
| 22 | [opencv-python-headless](https://pypi.org/project/opencv-python-headless/) 5.1.0.95 | صور | حزمة صندوق | رؤية حاسوبية: كشف وتحويل وتحرير | 15.6 MB | Apache 2.0 | #384 | 4 |
| 23 | [pillow](https://pypi.org/project/pillow/) 13.0.0 | صور | اعتمادية بوت | قراءة الصور وتحويلها وتصغيرها | 2.7 MB | MIT-CMU | #41 | 4 |
| 24 | [rapidocr-onnxruntime](https://pypi.org/project/rapidocr-onnxruntime/) 1.4.4 | صور | حزمة صندوق | OCR خفيف بلا Tesseract يدعم العربية | 14.9 MB | Apache-2.0 | #1774 | 4 |
| 25 | [scikit-image](https://pypi.org/project/scikit-image/) 0.26.0 | صور | حزمة صندوق | معالجة صور علمية | 11.3 MB | BSD License | #616 | 4 |
| 26 | [edge-tts](https://pypi.org/project/edge-tts/) 7.4.2 | وسائط | اعتمادية بوت | أصوات Microsoft للنطق (مستخدم عندنا) | 51 KB | LGPL-3.0-only AND MIT (copyleft) | #1237 | 5 |
| 27 | [faster-whisper](https://pypi.org/project/faster-whisper/) 1.2.1 | وسائط | حزمة صندوق | تفريغ صوت سريع بنموذج Whisper | 1.1 MB | MIT | #804 | 5 |
| 28 | [librosa](https://pypi.org/project/librosa/) 1.0.1 | وسائط | حزمة صندوق | تحليل الصوت والموسيقى | 0.3 MB | ISC | #1181 | 5 |
| 29 | [moviepy](https://pypi.org/project/moviepy/) 2.2.1 | وسائط | حزمة صندوق | تحرير فيديو بالكود | 0.1 MB | MIT License | #1850 | 5 |
| 30 | [pydub](https://pypi.org/project/pydub/) 0.25.1 | وسائط | حزمة صندوق | تحرير الصوت: قص ودمج وتحويل | 32 KB | MIT | #971 | 5 |
| 31 | [yt-dlp](https://pypi.org/project/yt-dlp/) 2026.12.6 | وسائط | أداة ملفوفة | تنزيل فيديو وصوت من مئات المواقع | 3.2 MB | Unlicense | #795 | 5 |
| 32 | [beautifulsoup4](https://pypi.org/project/beautifulsoup4/) 4.15.0 | ويب | حزمة صندوق | تحليل HTML | 0.1 MB | MIT License | #112 | 6 |
| 33 | [httpx](https://pypi.org/project/httpx/) 0.29.0 | ويب | اعتمادية بوت | عميل HTTP async | 74 KB | BSD-3-Clause | #31 | 6 |
| 34 | [lxml](https://pypi.org/project/lxml/) 6.2.1 | ويب | حزمة صندوق | XML وHTML سريع | 3.5 MB | BSD-3-Clause | #82 | 6 |
| 35 | [playwright](https://pypi.org/project/playwright/) 1.65.3 | ويب | حزمة صندوق | تشغيل متصفح حقيقي | 38.2 MB | Apache-2.0 | #244 | 6 |
| 36 | [trafilatura](https://pypi.org/project/trafilatura/) 2.4.0 | ويب | حزمة صندوق | استخراج نص المقال من الصفحة | 0.2 MB | Apache-2.0 | #934 | 6 |
| 37 | [camel-tools](https://pypi.org/project/camel-tools/) 1.6.0 | NLP | حزمة صندوق | تحليل صرفي ولهجات عربية | 0.1 MB | MIT | - | 7 |
| 38 | [langdetect](https://pypi.org/project/langdetect/) 1.0.9 | NLP | اعتمادية بوت | كشف لغة النص | 1.0 MB | MIT | #1140 | 7 |
| 39 | [nltk](https://pypi.org/project/nltk/) 3.10.4 | NLP | حزمة صندوق | أدوات لغوية كلاسيكية | 1.7 MB | Apache License, Version 2.0 | #487 | 7 |
| 40 | [pyarabic](https://pypi.org/project/pyarabic/) 0.6.15 | NLP | اعتمادية بوت | أدوات عربية: تشكيل وتطبيع وأرقام | 0.1 MB | GPL (copyleft) | #10734 | 7 |
| 41 | [rapidfuzz](https://pypi.org/project/rapidfuzz/) 3.14.7 | NLP | اعتمادية بوت | مطابقة تقريبية سريعة للنصوص | 1.1 MB | MIT | #242 | 7 |
| 42 | [sentence-transformers](https://pypi.org/project/sentence-transformers/) 6.3.0 | NLP | حزمة صندوق | تضمينات نصية وبحث دلالي | 0.8 MB | Apache-2.0 | #810 | 7 |
| 43 | [spacy](https://pypi.org/project/spacy/) 3.8.18 | NLP | حزمة صندوق | تحليل لغوي وكيانات | 6.5 MB | MIT | #756 | 7 |
| 44 | [transformers](https://pypi.org/project/transformers/) 5.27.0 | NLP | حزمة صندوق | كل نماذج Hugging Face | 14.0 MB | Apache 2.0 License | #276 | 7 |
| 45 | [networkx](https://pypi.org/project/networkx/) 3.7 | علوم | حزمة صندوق | رسوم الشبكات والمسارات | 2.1 MB | BSD-3-Clause | #122 | 8 |
| 46 | [scipy](https://pypi.org/project/scipy/) 1.18.1 | علوم | حزمة صندوق | إحصاء وتحسين ومعالجة إشارة | 20.5 MB | BSD License | #86 | 8 |
| 47 | [statsmodels](https://pypi.org/project/statsmodels/) 0.15.0 | علوم | حزمة صندوق | إحصاء واقتصاد قياسي وسلاسل زمنية | 9.8 MB | BSD-3-Clause | #528 | 8 |
| 48 | [sympy](https://pypi.org/project/sympy/) 1.14.0 | علوم | حزمة صندوق | رياضيات رمزية: حل ومشتقات وتكامل | 6.3 MB | BSD | #193 | 8 |
| 49 | [browser-use](https://pypi.org/project/browser-use/) 1.0.9 | أتمتة | حزمة صندوق | وكيل متصفح يقوده نموذج لغوي | 0.3 MB | MIT | #1452 | 9 |
| 50 | [e2b-desktop](https://pypi.org/project/e2b-desktop/) 2.7.2 | أتمتة | اعتمادية بوت | سطح مكتب افتراضي سحابي بلقطات شاشة | 10 KB | MIT | #6418 | 9 |

## npm (50)

| # | المكتبة | الفئة | النوع | لماذا | الحجم | الترخيص | الإحصاء | دفعة |
|---|---|---|---|---|---|---|---|---|
| 1 | [better-sqlite3](https://www.npmjs.com/package/better-sqlite3) 13.2.0 | بيانات | حزمة صندوق | SQLite سريع متزامن | 27.8 MB | MIT | 71.7M/شهر | 2 |
| 2 | [chart.js](https://www.npmjs.com/package/chart.js) 4.6.3 | بيانات | حزمة صندوق | رسوم بيانية جاهزة | 6.6 MB | MIT | 0.0M/شهر | 2 |
| 3 | [csv-parse](https://www.npmjs.com/package/csv-parse) 7.0.3 | بيانات | حزمة صندوق | تحليل CSV على التدفق | 1.6 MB | MIT | 119.3M/شهر | 2 |
| 4 | [d3](https://www.npmjs.com/package/d3) 7.9.2 | بيانات | حزمة صندوق | رسوم بيانية مخصصة | 0.9 MB | ISC | 146.2M/شهر | 2 |
| 5 | [papaparse](https://www.npmjs.com/package/papaparse) 5.7.1 | بيانات | حزمة صندوق | CSV قوي | 0.3 MB | MIT | 107.7M/شهر | 2 |
| 6 | [docx](https://www.npmjs.com/package/docx) 9.16.2 | مستندات | حزمة صندوق | إنشاء Word | 20.6 MB | MIT | 50.8M/شهر | 3 |
| 7 | [exceljs](https://www.npmjs.com/package/exceljs) 4.4.0 | مستندات | حزمة صندوق | Excel مع تنسيق | 21.8 MB | MIT | 121.3M/شهر | 3 |
| 8 | [highlight.js](https://www.npmjs.com/package/highlight.js) 11.12.0 | مستندات | حزمة صندوق | تلوين الكود بكل اللغات | 5.5 MB | BSD-3-Clause | 238.0M/شهر | 3 |
| 9 | [mammoth](https://www.npmjs.com/package/mammoth) 1.13.1 | مستندات | حزمة صندوق | Word إلى HTML نظيف | 1.7 MB | BSD-2-Clause | 70.1M/شهر | 3 |
| 10 | [markdown-it](https://www.npmjs.com/package/markdown-it) 15.0.3 | مستندات | حزمة صندوق | Markdown قابل للتوسعة | 2.1 MB | MIT | 170.3M/شهر | 3 |
| 11 | [marked](https://www.npmjs.com/package/marked) 18.4.0 | مستندات | حزمة صندوق | Markdown إلى HTML | 0.6 MB | MIT | 562.8M/شهر | 3 |
| 12 | [pdf-lib](https://www.npmjs.com/package/pdf-lib) 1.17.1 | مستندات | حزمة صندوق | إنشاء وتعديل PDF | 19.5 MB | MIT | 143.0M/شهر | 3 |
| 13 | [pdfjs-dist](https://www.npmjs.com/package/pdfjs-dist) 6.5.438 | مستندات | حزمة صندوق | عرض واستخراج نص PDF (Mozilla) | 37.6 MB | Apache-2.0 | 255.6M/شهر | 3 |
| 14 | [pdfkit](https://www.npmjs.com/package/pdfkit) 0.21.0 | مستندات | حزمة صندوق | توليد PDF | 4.8 MB | MIT | 79.3M/شهر | 3 |
| 15 | [xlsx](https://www.npmjs.com/package/xlsx) 0.18.5 | مستندات | حزمة صندوق | قراءة وكتابة Excel | 7.5 MB | Apache-2.0 | 61.5M/شهر | 3 |
| 16 | [jimp](https://www.npmjs.com/package/jimp) 2.3.0 | صور | حزمة صندوق | معالجة صور بجافاسكربت صرف | 4.7 MB | MIT | 18.0M/شهر | 4 |
| 17 | [sharp](https://www.npmjs.com/package/sharp) 0.35.6 | صور | أداة ملفوفة | تحويل وتصغير الصور بسرعة عالية | 1.0 MB | Apache-2.0 | 706.2M/شهر | 4 |
| 18 | [tesseract.js](https://www.npmjs.com/package/tesseract.js) 7.0.0 | صور | حزمة صندوق | OCR في المتصفح أو Node | 1.4 MB | Apache-2.0 | 27.0M/شهر | 4 |
| 19 | [ffmpeg-static](https://www.npmjs.com/package/ffmpeg-static) 5.3.0 | وسائط | أداة ملفوفة | ملف ffmpeg جاهز | 48 KB | GPL-3.0-or-later (copyleft) | 0.0M/شهر | 5 |
| 20 | [fluent-ffmpeg](https://www.npmjs.com/package/fluent-ffmpeg) 2.1.3 | وسائط | حزمة صندوق | واجهة بسيطة لـ ffmpeg | 12.4 MB | MIT | 0.0M/شهر | 5 |
| 21 | [@mozilla/readability](https://www.npmjs.com/package/@mozilla/readability) 0.6.0 | ويب | حزمة صندوق | استخراج نص المقال (وضع القراءة) | 0.2 MB | Apache-2.0 | 19.0M/شهر | 6 |
| 22 | [axios](https://www.npmjs.com/package/axios) 1.22.0 | ويب | حزمة صندوق | طلبات HTTP | 2.3 MB | MIT | 604.3M/شهر | 6 |
| 23 | [cheerio](https://www.npmjs.com/package/cheerio) 1.2.0 | ويب | حزمة صندوق | تحليل HTML بأسلوب jQuery | 1.0 MB | MIT | 150.1M/شهر | 6 |
| 24 | [express](https://www.npmjs.com/package/express) 5.3.0 | ويب | حزمة صندوق | خادم ويب كلاسيكي | 77 KB | MIT | 856.9M/شهر | 6 |
| 25 | [fastify](https://www.npmjs.com/package/fastify) 5.12.8 | ويب | حزمة صندوق | خادم ويب سريع | 3.0 MB | MIT | 98.5M/شهر | 6 |
| 26 | [got](https://www.npmjs.com/package/got) 16.2.0 | ويب | حزمة صندوق | طلبات HTTP حديثة | 0.5 MB | MIT | 215.3M/شهر | 6 |
| 27 | [jsdom](https://www.npmjs.com/package/jsdom) 31.0.1 | ويب | حزمة صندوق | DOM كامل في Node | 6.9 MB | MIT | 676.7M/شهر | 6 |
| 28 | [playwright](https://www.npmjs.com/package/playwright) 1.65.2 | ويب | أداة ملفوفة | متصفحات متعددة وأتمتة | 5.1 MB | Apache-2.0 | 747.1M/شهر | 6 |
| 29 | [puppeteer](https://www.npmjs.com/package/puppeteer) 26.0.0 | ويب | أداة ملفوفة | تحكم بمتصفح Chrome | 43 KB | Apache-2.0 | 64.6M/شهر | 6 |
| 30 | [turndown](https://www.npmjs.com/package/turndown) 7.2.5 | ويب | حزمة صندوق | HTML إلى Markdown | 0.2 MB | MIT | 74.3M/شهر | 6 |
| 31 | [ws](https://www.npmjs.com/package/ws) 8.23.1 | ويب | حزمة صندوق | WebSocket | 0.2 MB | MIT | 1757.4M/شهر | 6 |
| 32 | [@huggingface/transformers](https://www.npmjs.com/package/@huggingface/transformers) 4.3.2 | NLP | حزمة صندوق | نماذج HF تعمل في Node بلا Python | 10.0 MB | Apache-2.0 | 0.0M/شهر | 7 |
| 33 | [mathjs](https://www.npmjs.com/package/mathjs) 15.3.0 | علوم | حزمة صندوق | رياضيات ومصفوفات ووحدات | 9.5 MB | Apache-2.0 | 22.0M/شهر | 8 |
| 34 | [commander](https://www.npmjs.com/package/commander) 15.1.0 | أتمتة | حزمة صندوق | أدوات سطر أوامر | 0.2 MB | MIT | 3189.3M/شهر | 9 |
| 35 | [node-cron](https://www.npmjs.com/package/node-cron) 4.6.0 | أتمتة | حزمة صندوق | جدولة مهام | 0.3 MB | ISC | 30.0M/شهر | 9 |
| 36 | [date-fns](https://www.npmjs.com/package/date-fns) 4.4.0 | أدوات | حزمة صندوق | حساب التواريخ | 10.9 MB | MIT | 507.7M/شهر | 10 |
| 37 | [dayjs](https://www.npmjs.com/package/dayjs) 1.11.23 | أدوات | حزمة صندوق | تواريخ خفيفة | 0.7 MB | MIT | 472.4M/شهر | 10 |
| 38 | [jsbarcode](https://www.npmjs.com/package/jsbarcode) 3.12.3 | أدوات | حزمة صندوق | توليد باركود | 0.6 MB | MIT | 0.0M/شهر | 10 |
| 39 | [lodash](https://www.npmjs.com/package/lodash) 4.18.1 | أدوات | حزمة صندوق | أدوات بيانات عامة | 1.4 MB | MIT | 857.0M/شهر | 10 |
| 40 | [nanoid](https://www.npmjs.com/package/nanoid) 6.0.2 | أدوات | حزمة صندوق | معرّفات عشوائية | 15 KB | MIT | 1631.7M/شهر | 10 |
| 41 | [qrcode](https://www.npmjs.com/package/qrcode) 1.5.4 | أدوات | حزمة صندوق | توليد QR | 0.1 MB | MIT | 0.0M/شهر | 10 |
| 42 | [uuid](https://www.npmjs.com/package/uuid) 14.0.3 | أدوات | حزمة صندوق | معرّفات UUID | 66 KB | MIT | 1630.2M/شهر | 10 |
| 43 | [yaml](https://www.npmjs.com/package/yaml) 2.9.1 | أدوات | حزمة صندوق | YAML كامل | 0.7 MB | ISC | 1356.6M/شهر | 10 |
| 44 | [esbuild](https://www.npmjs.com/package/esbuild) 0.28.2 | برمجة | حزمة صندوق | تجميع وتصغير فوري | 0.1 MB | MIT | 1815.3M/شهر | 10 |
| 45 | [eslint](https://www.npmjs.com/package/eslint) 10.16.0 | برمجة | حزمة صندوق | فحص جافاسكربت | 3.0 MB | MIT | 876.6M/شهر | 10 |
| 46 | [prettier](https://www.npmjs.com/package/prettier) 3.10.2 | برمجة | حزمة صندوق | تنسيق الكود لعشرات اللغات | 11.5 MB | MIT | 792.7M/شهر | 10 |
| 47 | [tsx](https://www.npmjs.com/package/tsx) 4.23.15 | برمجة | حزمة صندوق | تشغيل TypeScript مباشرة | 0.4 MB | MIT | 599.5M/شهر | 10 |
| 48 | [typescript](https://www.npmjs.com/package/typescript) 7.0.2 | برمجة | حزمة صندوق | مترجم TypeScript | 2.5 MB | Apache-2.0 | 1840.4M/شهر | 10 |
| 49 | [vite](https://www.npmjs.com/package/vite) 8.4.1 | برمجة | حزمة صندوق | بناء مواقع سريع | 2.6 MB | MIT | 1191.3M/شهر | 10 |
| 50 | [zod](https://www.npmjs.com/package/zod) 4.6.7 | برمجة | حزمة صندوق | تحقق بيانات بأنواع TypeScript | 6.1 MB | MIT | 1925.0M/شهر | 10 |

## GitHub (50)

| # | المكتبة | الفئة | النوع | لماذا | الحجم | الترخيص | الإحصاء | دفعة |
|---|---|---|---|---|---|---|---|---|
| 1 | [chroma-core/chroma](https://github.com/chroma-core/chroma)  | بيانات | حزمة صندوق | قاعدة متجهات خفيفة | - | Apache-2.0 | 29.8k ★ | 2 |
| 2 | [duckdb/duckdb](https://github.com/duckdb/duckdb)  | بيانات | حزمة صندوق | SQL تحليلي مدمج | - | MIT | 43.8k ★ | 2 |
| 3 | [lancedb/lancedb](https://github.com/lancedb/lancedb)  | بيانات | حزمة صندوق | قاعدة متجهات مدمجة | - | Apache-2.0 | 12.1k ★ | 2 |
| 4 | [pola-rs/polars](https://github.com/pola-rs/polars)  | بيانات | حزمة صندوق | جداول سريعة | - | MIT | 40.8k ★ | 2 |
| 5 | [qdrant/qdrant](https://github.com/qdrant/qdrant)  | بيانات | أداة ملفوفة | قاعدة متجهات | - | Apache-2.0 | 35.9k ★ | 2 |
| 6 | [simonw/datasette](https://github.com/simonw/datasette)  | بيانات | أداة ملفوفة | واجهة ويب لقواعد SQLite | - | Apache-2.0 | 11.8k ★ | 2 |
| 7 | [Stirling-Tools/Stirling-PDF](https://github.com/Stirling-Tools/Stirling-PDF)  | مستندات | أداة ملفوفة | أدوات PDF كاملة | - | MIT | 98.3k ★ | 3 |
| 8 | [Unstructured-IO/unstructured](https://github.com/Unstructured-IO/unstructured)  | مستندات | حزمة صندوق | تقطيع المستندات لأجزاء | - | Apache-2.0 | 15.8k ★ | 3 |
| 9 | [docling-project/docling](https://github.com/docling-project/docling)  | مستندات | حزمة صندوق | فهم PDF بجداوله ومخططاته | - | MIT | 71.5k ★ | 3 |
| 10 | [jgm/pandoc](https://github.com/jgm/pandoc)  | مستندات | أداة ملفوفة | تحويل بين عشرات صيغ المستندات | - | غير مؤكد | 47.3k ★ | 3 |
| 11 | [microsoft/markitdown](https://github.com/microsoft/markitdown)  | مستندات | حزمة صندوق | ملفات إلى Markdown | - | MIT | 200.2k ★ | 3 |
| 12 | [ImageMagick/ImageMagick](https://github.com/ImageMagick/ImageMagick)  | صور | أداة ملفوفة | تحرير صور من سطر الأوامر | - | غير مؤكد | 18.0k ★ | 4 |
| 13 | [huggingface/diffusers](https://github.com/huggingface/diffusers)  | صور | حزمة صندوق | توليد صور | - | Apache-2.0 | 35.0k ★ | 4 |
| 14 | [opencv/opencv](https://github.com/opencv/opencv)  | صور | حزمة صندوق | رؤية حاسوبية | - | Apache-2.0 | 91.9k ★ | 4 |
| 15 | [tesseract-ocr/tesseract](https://github.com/tesseract-ocr/tesseract)  | صور | أداة ملفوفة | محرك OCR كلاسيكي | - | Apache-2.0 | 77.8k ★ | 4 |
| 16 | [ultralytics/ultralytics](https://github.com/ultralytics/ultralytics)  | صور | حزمة صندوق | كشف الأشياء YOLO | - | AGPL (copyleft قوي) | 64.0k ★ | 4 |
| 17 | [FFmpeg/FFmpeg](https://github.com/FFmpeg/FFmpeg)  | وسائط | أداة ملفوفة | تحويل الصوت والفيديو | - | LGPL (copyleft) | 69.0k ★ | 5 |
| 18 | [SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper)  | وسائط | حزمة صندوق | Whisper أسرع | - | MIT | 27.3k ★ | 5 |
| 19 | [ggml-org/whisper.cpp](https://github.com/ggml-org/whisper.cpp)  | وسائط | أداة ملفوفة | Whisper بلا بايثون | - | MIT | 56.0k ★ | 5 |
| 20 | [mikf/gallery-dl](https://github.com/mikf/gallery-dl)  | وسائط | أداة ملفوفة | تنزيل معارض الصور | - | LGPL (copyleft) | 20.8k ★ | 5 |
| 21 | [openai/whisper](https://github.com/openai/whisper)  | وسائط | حزمة صندوق | تفريغ الصوت | - | MIT | 114.4k ★ | 5 |
| 22 | [rhasspy/piper](https://github.com/rhasspy/piper)  | وسائط | أداة ملفوفة | نطق محلي سريع | - | MIT | 11.3k ★ | 5 |
| 23 | [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp)  | وسائط | أداة ملفوفة | تنزيل وسائط من مواقع | - | Unlicense | 213.7k ★ | 5 |
| 24 | [firecrawl/firecrawl](https://github.com/firecrawl/firecrawl)  | ويب | أداة ملفوفة | تحويل المواقع إلى بيانات نظيفة | - | AGPL (copyleft قوي) | 218.0k ★ | 6 |
| 25 | [unclecode/crawl4ai](https://github.com/unclecode/crawl4ai)  | ويب | حزمة صندوق | زاحف ويب مناسب للنماذج | - | Apache-2.0 | 88.6k ★ | 6 |
| 26 | [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp)  | NLP | أداة ملفوفة | تشغيل نماذج محلية | - | MIT | 137.9k ★ | 7 |
| 27 | [huggingface/transformers](https://github.com/huggingface/transformers)  | NLP | حزمة صندوق | مكتبة نماذج HF | - | Apache-2.0 | 169.7k ★ | 7 |
| 28 | [run-llama/llama_index](https://github.com/run-llama/llama_index)  | NLP | حزمة صندوق | بحث في مستندات المستخدم (RAG) | - | MIT | 53.2k ★ | 7 |
| 29 | [browser-use/browser-use](https://github.com/browser-use/browser-use)  | أتمتة | حزمة صندوق | وكيل متصفح | - | MIT | 122.9k ★ | 9 |
| 30 | [e2b-dev/desktop](https://github.com/e2b-dev/desktop)  | أتمتة | اعتمادية بوت | سطح مكتب افتراضي | - | Apache-2.0 | 1.6k ★ | 9 |
| 31 | [langgenius/dify](https://github.com/langgenius/dify)  | أتمتة | أداة ملفوفة | منصة تطبيقات ذكاء اصطناعي | - | Apache-2.0 | 162.5k ★ | 9 |
| 32 | [n8n-io/n8n](https://github.com/n8n-io/n8n)  | أتمتة | أداة ملفوفة | أتمتة مرئية بين الخدمات | - | غير مؤكد | 213.4k ★ | 9 |
| 33 | [jqlang/jq](https://github.com/jqlang/jq)  | أدوات | أداة ملفوفة | معالجة JSON من سطر الأوامر | - | MIT | 36.7k ★ | 10 |
| 34 | [aquasecurity/trivy](https://github.com/aquasecurity/trivy)  | أمان | أداة ملفوفة | فحص ثغرات الحزم | - | Apache-2.0 | 40.1k ★ | 10 |
| 35 | [gitleaks/gitleaks](https://github.com/gitleaks/gitleaks)  | أمان | أداة ملفوفة | كشف الأسرار المسربة في الكود | - | MIT | 31.6k ★ | 10 |
| 36 | [semgrep/semgrep](https://github.com/semgrep/semgrep)  | أمان | أداة ملفوفة | فحص أمني للكود | - | LGPL (copyleft) | 18.2k ★ | 10 |
| 37 | [Aider-AI/aider](https://github.com/Aider-AI/aider)  | برمجة | أداة ملفوفة | تعديل مستودعات بمساعدة نموذج | - | Apache-2.0 | 50.4k ★ | 10 |
| 38 | [BurntSushi/ripgrep](https://github.com/BurntSushi/ripgrep)  | برمجة | أداة ملفوفة | بحث سريع في الكود | - | Unlicense | 70.9k ★ | 10 |
| 39 | [OpenHands/OpenHands](https://github.com/OpenHands/OpenHands)  | برمجة | أداة ملفوفة | وكيل مطوّر كامل (ثقيل) | - | MIT | 95.0k ★ | 10 |
| 40 | [ast-grep/ast-grep](https://github.com/ast-grep/ast-grep)  | برمجة | أداة ملفوفة | بحث وتعديل الكود بالبنية | - | MIT | 16.9k ★ | 10 |
| 41 | [astral-sh/ruff](https://github.com/astral-sh/ruff)  | برمجة | حزمة صندوق | فحص بايثون | - | MIT | 51.9k ★ | 10 |
| 42 | [astral-sh/uv](https://github.com/astral-sh/uv)  | برمجة | أداة ملفوفة | تثبيت حزم بايثون فائق السرعة | - | MIT | 93.1k ★ | 10 |
| 43 | [koalaman/shellcheck](https://github.com/koalaman/shellcheck)  | برمجة | أداة ملفوفة | فحص سكربتات bash | - | GPL (copyleft) | 40.4k ★ | 10 |
| 44 | [tree-sitter/tree-sitter](https://github.com/tree-sitter/tree-sitter)  | برمجة | حزمة صندوق | تحليل صياغي لكل اللغات | - | MIT | 27.8k ★ | 10 |
| 45 | [crewAIInc/crewAI](https://github.com/crewAIInc/crewAI)  | وكلاء | حزمة صندوق | فرق وكلاء | - | MIT | 61.6k ★ | 10 |
| 46 | [e2b-dev/E2B](https://github.com/e2b-dev/E2B)  | وكلاء | اعتمادية بوت | صناديق التنفيذ المعزولة (مستخدم) | - | Apache-2.0 | 15.2k ★ | 10 |
| 47 | [huggingface/smolagents](https://github.com/huggingface/smolagents)  | وكلاء | اعتمادية بوت | وكيل CodeAct (نفسه على PyPI) | - | Apache-2.0 | 30.7k ★ | 10 |
| 48 | [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph)  | وكلاء | حزمة صندوق | رسوم حالة للوكلاء | - | MIT | 45.9k ★ | 10 |
| 49 | [microsoft/autogen](https://github.com/microsoft/autogen)  | وكلاء | حزمة صندوق | وكلاء متعددون يتحاورون | - | غير مؤكد | 62.0k ★ | 10 |
| 50 | [pydantic/pydantic-ai](https://github.com/pydantic/pydantic-ai)  | وكلاء | حزمة صندوق | إطار وكلاء typed | - | MIT | 21.6k ★ | 10 |

## GitLab (50)

| # | المكتبة | الفئة | النوع | لماذا | الحجم | الترخيص | الإحصاء | دفعة |
|---|---|---|---|---|---|---|---|---|
| 1 | [cznic/sqlite](https://gitlab.com/cznic/sqlite)  | بيانات | أداة ملفوفة | SQLite بلغة Go | - | غير مؤكد | 515 ★ | 2 |
| 2 | [dalibo/postgresql_anonymizer](https://gitlab.com/dalibo/postgresql_anonymizer)  | بيانات | أداة ملفوفة | إخفاء هوية بيانات PostgreSQL | - | LICENSE | 299 ★ | 2 |
| 3 | [postgres-ai/database-lab](https://gitlab.com/postgres-ai/database-lab)  | بيانات | أداة ملفوفة | نسخ قواعد بيانات فوريا للاختبار | - | غير مؤكد | 353 ★ | 2 |
| 4 | [antora/antora](https://gitlab.com/antora/antora)  | مستندات | أداة ملفوفة | مولد مواقع توثيق | - | غير مؤكد | 603 ★ | 3 |
| 5 | [git-latexdiff/git-latexdiff](https://gitlab.com/git-latexdiff/git-latexdiff)  | مستندات | أداة ملفوفة | مقارنة نسخ LaTeX | - | غير مؤكد | 214 ★ | 3 |
| 6 | [mayan-edms/mayan-edms](https://gitlab.com/mayan-edms/mayan-edms)  | مستندات | أداة ملفوفة | نظام إدارة مستندات | - | LICENSE | 685 ★ | 3 |
| 7 | [pdfgrep/pdfgrep](https://gitlab.com/pdfgrep/pdfgrep)  | مستندات | أداة ملفوفة | بحث نصي داخل ملفات PDF | - | غير مؤكد | 274 ★ | 3 |
| 8 | [free-astro/siril](https://gitlab.com/free-astro/siril)  | صور | أداة ملفوفة | معالجة صور الفلك | - | GNU GPLv3 (copyleft) | 197 ★ | 4 |
| 9 | [inkscape/inkscape](https://gitlab.com/inkscape/inkscape)  | صور | أداة ملفوفة | تحرير SVG وتصديره من سطر الأوامر | - | LICENSE | 4031 ★ | 4 |
| 10 | [vgg/via-suite/via](https://gitlab.com/vgg/via-suite/via)  | صور | أداة ملفوفة | وسم الصور يدويا | - | غير مؤكد | 174 ★ | 4 |
| 11 | [wg1/jpeg-xl](https://gitlab.com/wg1/jpeg-xl)  | صور | أداة ملفوفة | صيغة صور JPEG XL | - | غير مؤكد | 175 ★ | 4 |
| 12 | [AOMediaCodec/SVT-AV1](https://gitlab.com/AOMediaCodec/SVT-AV1)  | وسائط | أداة ملفوفة | ترميز فيديو AV1 سريع | - | Clear BSD | 309 ★ | 5 |
| 13 | [storyteller-platform/storyteller](https://gitlab.com/storyteller-platform/storyteller)  | وسائط | أداة ملفوفة | كتب صوتية متزامنة مع النص | - | غير مؤكد | 240 ★ | 5 |
| 14 | [tinyMediaManager/tinyMediaManager](https://gitlab.com/tinyMediaManager/tinyMediaManager)  | وسائط | أداة ملفوفة | تنظيم مكتبة الأفلام | - | غير مؤكد | 264 ★ | 5 |
| 15 | [gnuwget/wget2](https://gitlab.com/gnuwget/wget2)  | ويب | أداة ملفوفة | تنزيل مواقع وملفات | - | غير مؤكد | 460 ★ | 6 |
| 16 | [QEF/q-e](https://gitlab.com/QEF/q-e)  | علوم | أداة ملفوفة | محاكاة مواد كمومية | - | غير مؤكد | 218 ★ | 8 |
| 17 | [armadillo-lib/armadillo-code](https://gitlab.com/armadillo-lib/armadillo-code)  | علوم | أداة ملفوفة | جبر خطي C++ بواجهة بسيطة | - | غير مؤكد | 268 ★ | 8 |
| 18 | [ase/ase](https://gitlab.com/ase/ase)  | علوم | حزمة صندوق | محاكاة ذرية بايثون | - | غير مؤكد | 516 ★ | 8 |
| 19 | [graphviz/graphviz](https://gitlab.com/graphviz/graphviz)  | علوم | أداة ملفوفة | رسم المخططات من نص (DOT) | - | غير مؤكد | 1476 ★ | 8 |
| 20 | [kicad/code/kicad](https://gitlab.com/kicad/code/kicad)  | علوم | أداة ملفوفة | تصميم دوائر إلكترونية | - | غير مؤكد | 1112 ★ | 8 |
| 21 | [libeigen/eigen](https://gitlab.com/libeigen/eigen)  | علوم | أداة ملفوفة | جبر خطي C++ | - | غير مؤكد | 1206 ★ | 8 |
| 22 | [nsnam/ns-3-dev](https://gitlab.com/nsnam/ns-3-dev)  | علوم | أداة ملفوفة | محاكاة الشبكات | - | غير مؤكد | 281 ★ | 8 |
| 23 | [petsc/petsc](https://gitlab.com/petsc/petsc)  | علوم | أداة ملفوفة | حل معادلات كبيرة | - | غير مؤكد | 189 ★ | 8 |
| 24 | [dependabot-gitlab/dependabot](https://gitlab.com/dependabot-gitlab/dependabot)  | أتمتة | أداة ملفوفة | تحديث التبعيات تلقائيا | - | غير مؤكد | 382 ★ | 9 |
| 25 | [famedly/conduit](https://gitlab.com/famedly/conduit)  | أتمتة | أداة ملفوفة | خادم Matrix للمراسلة | - | غير مؤكد | 965 ★ | 9 |
| 26 | [gitlab-org/cli](https://gitlab.com/gitlab-org/cli)  | أتمتة | أداة ملفوفة | GitLab من سطر الأوامر | - | غير مؤكد | 1159 ★ | 9 |
| 27 | [gitlab-org/gitlab-runner](https://gitlab.com/gitlab-org/gitlab-runner)  | أتمتة | أداة ملفوفة | تشغيل مهام CI | - | غير مؤكد | 2601 ★ | 9 |
| 28 | [gitlab-org/ruby/gems/gitlab-triage](https://gitlab.com/gitlab-org/ruby/gems/gitlab-triage)  | أتمتة | أداة ملفوفة | فرز القضايا تلقائيا | - | غير مؤكد | 224 ★ | 9 |
| 29 | [glitchtip/glitchtip-backend](https://gitlab.com/glitchtip/glitchtip-backend)  | أتمتة | أداة ملفوفة | تتبع الأخطاء | - | غير مؤكد | 370 ★ | 9 |
| 30 | [libvirt/libvirt](https://gitlab.com/libvirt/libvirt)  | أتمتة | أداة ملفوفة | إدارة الآلات الافتراضية | - | غير مؤكد | 265 ★ | 9 |
| 31 | [mailman/mailman](https://gitlab.com/mailman/mailman)  | أتمتة | أداة ملفوفة | قوائم بريدية | - | غير مؤكد | 297 ★ | 9 |
| 32 | [qemu-project/qemu](https://gitlab.com/qemu-project/qemu)  | أتمتة | أداة ملفوفة | محاكاة أجهزة كاملة | - | غير مؤكد | 1080 ★ | 9 |
| 33 | [r2devops/hub](https://gitlab.com/r2devops/hub)  | أتمتة | أداة ملفوفة | قوالب CI جاهزة | - | غير مؤكد | 198 ★ | 9 |
| 34 | [CalcProgrammer1/OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB)  | أدوات | أداة ملفوفة | التحكم بإضاءة الأجهزة | - | غير مؤكد | 3525 ★ | 10 |
| 35 | [catamphetamine/libphonenumber-js](https://gitlab.com/catamphetamine/libphonenumber-js)  | أدوات | حزمة صندوق | تحليل أرقام الهاتف وتنسيقها | - | غير مؤكد | 347 ★ | 10 |
| 36 | [duplicity/duplicity](https://gitlab.com/duplicity/duplicity)  | أدوات | أداة ملفوفة | نسخ احتياطي مشفر | - | غير مؤكد | 287 ★ | 10 |
| 37 | [mojo42/Jirafeau](https://gitlab.com/mojo42/Jirafeau)  | أدوات | أداة ملفوفة | رفع الملفات ومشاركتها | - | غير مؤكد | 271 ★ | 10 |
| 38 | [procps-ng/procps](https://gitlab.com/procps-ng/procps)  | أدوات | أداة ملفوفة | مراقبة العمليات | - | غير مؤكد | 321 ★ | 10 |
| 39 | [timvisee/ffsend](https://gitlab.com/timvisee/ffsend)  | أدوات | أداة ملفوفة | مشاركة ملفات مشفرة | - | غير مؤكد | 323 ★ | 10 |
| 40 | [timvisee/send](https://gitlab.com/timvisee/send)  | أدوات | أداة ملفوفة | خدمة مشاركة ملفات خاصة | - | غير مؤكد | 308 ★ | 10 |
| 41 | [akihe/radamsa](https://gitlab.com/akihe/radamsa)  | أمان | أداة ملفوفة | توليد مدخلات اختبار عشوائية | - | غير مؤكد | 285 ★ | 10 |
| 42 | [apparmor/apparmor](https://gitlab.com/apparmor/apparmor)  | أمان | أداة ملفوفة | عزل التطبيقات | - | غير مؤكد | 211 ★ | 10 |
| 43 | [cryptsetup/cryptsetup](https://gitlab.com/cryptsetup/cryptsetup)  | أمان | أداة ملفوفة | تشفير الأقراص | - | غير مؤكد | 855 ★ | 10 |
| 44 | [exploit-database/exploitdb](https://gitlab.com/exploit-database/exploitdb)  | أمان | أداة ملفوفة | قاعدة ثغرات معروفة | - | غير مؤكد | 270 ★ | 10 |
| 45 | [gnutls/gnutls](https://gitlab.com/gnutls/gnutls)  | أمان | أداة ملفوفة | TLS وتشفير | - | غير مؤكد | 326 ★ | 10 |
| 46 | [sequoia-pgp/sequoia](https://gitlab.com/sequoia-pgp/sequoia)  | أمان | أداة ملفوفة | PGP بلغة Rust | - | غير مؤكد | 491 ★ | 10 |
| 47 | [wireshark/wireshark](https://gitlab.com/wireshark/wireshark)  | أمان | أداة ملفوفة | تحليل حزم الشبكة | - | غير مؤكد | 1682 ★ | 10 |
| 48 | [buildroot.org/buildroot](https://gitlab.com/buildroot.org/buildroot)  | برمجة | أداة ملفوفة | بناء أنظمة لينكس مدمجة | - | غير مؤكد | 162 ★ | 10 |
| 49 | [eidheim/Simple-Web-Server](https://gitlab.com/eidheim/Simple-Web-Server)  | برمجة | أداة ملفوفة | خادم ويب C++ خفيف | - | غير مؤكد | 273 ★ | 10 |
| 50 | [esr/reposurgeon](https://gitlab.com/esr/reposurgeon)  | برمجة | أداة ملفوفة | تحويل وتعديل مستودعات الإصدارات | - | LICENSE | 164 ★ | 10 |

## Hugging Face (50)

| # | المكتبة | الفئة | النوع | لماذا | الحجم | الترخيص | الإحصاء | دفعة |
|---|---|---|---|---|---|---|---|---|
| 1 | [google/tapas-base-finetuned-wtq](https://huggingface.co/google/tapas-base-finetuned-wtq)  | بيانات | نموذج/بيانات | أسئلة على الجداول | - | apache-2.0 | 11k تنزيل | 2 |
| 2 | [microsoft/table-transformer-structure-recognition](https://huggingface.co/microsoft/table-transformer-structure-recognition)  | مستندات | نموذج/بيانات | فهم بنية الجداول في الصور | 29M معامل | mit | 1102k تنزيل | 3 |
| 3 | [microsoft/trocr-small-handwritten](https://huggingface.co/microsoft/trocr-small-handwritten)  | مستندات | نموذج/بيانات | قراءة الخط اليدوي | - | غير مؤكد | 324k تنزيل | 3 |
| 4 | [naver-clova-ix/donut-base-finetuned-docvqa](https://huggingface.co/naver-clova-ix/donut-base-finetuned-docvqa)  | مستندات | نموذج/بيانات | أسئلة عن صور المستندات | - | mit | 8k تنزيل | 3 |
| 5 | [Salesforce/blip-image-captioning-base](https://huggingface.co/Salesforce/blip-image-captioning-base)  | صور | نموذج/بيانات | وصف الصور | - | bsd-3-clause | 966k تنزيل | 4 |
| 6 | [ZhengPeng7/BiRefNet](https://huggingface.co/ZhengPeng7/BiRefNet)  | صور | نموذج/بيانات | إزالة خلفية الصور | 221M معامل | mit | 766k تنزيل | 4 |
| 7 | [briaai/RMBG-2.0](https://huggingface.co/briaai/RMBG-2.0)  | صور | نموذج/بيانات | إزالة خلفية (ترخيص غير تجاري) | 221M معامل | other (غير تجاري: للاستعمال الشخصي فقط) | 370k تنزيل | 4 |
| 8 | [depth-anything/Depth-Anything-V2-Small-hf](https://huggingface.co/depth-anything/Depth-Anything-V2-Small-hf)  | صور | نموذج/بيانات | تقدير العمق من صورة | 25M معامل | apache-2.0 | 1253k تنزيل | 4 |
| 9 | [facebook/dinov2-small](https://huggingface.co/facebook/dinov2-small)  | صور | نموذج/بيانات | تمثيل الصور للبحث عن المشابه | 22M معامل | apache-2.0 | 2285k تنزيل | 4 |
| 10 | [google/vit-base-patch16-224](https://huggingface.co/google/vit-base-patch16-224)  | صور | نموذج/بيانات | تصنيف الصور | 87M معامل | apache-2.0 | 9618k تنزيل | 4 |
| 11 | [microsoft/Florence-2-base](https://huggingface.co/microsoft/Florence-2-base)  | صور | نموذج/بيانات | وصف الصور وكشف الأشياء وOCR | 232M معامل | mit | 19002k تنزيل | 4 |
| 12 | [openai/clip-vit-base-patch32](https://huggingface.co/openai/clip-vit-base-patch32)  | صور | نموذج/بيانات | ربط الصور بالنص وتصنيف بلا تدريب | - | غير مؤكد | 16125k تنزيل | 4 |
| 13 | [stabilityai/stable-diffusion-xl-base-1.0](https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0)  | صور | نموذج/بيانات | توليد صور | 2.6B معامل | openrail++ | 4769k تنزيل | 4 |
| 14 | [ResembleAI/chatterbox](https://huggingface.co/ResembleAI/chatterbox)  | وسائط | نموذج/بيانات | نطق معبّر مفتوح | - | mit | 3549k تنزيل | 5 |
| 15 | [Systran/faster-whisper-small](https://huggingface.co/Systran/faster-whisper-small)  | وسائط | نموذج/بيانات | تفريغ صوت سريع على CPU | - | mit | 8289k تنزيل | 5 |
| 16 | [coqui/XTTS-v2](https://huggingface.co/coqui/XTTS-v2)  | وسائط | نموذج/بيانات | نطق باستنساخ صوت | - | other (غير تجاري: للاستعمال الشخصي فقط) | 4426k تنزيل | 5 |
| 17 | [facebook/musicgen-small](https://huggingface.co/facebook/musicgen-small)  | وسائط | نموذج/بيانات | توليد موسيقى من وصف | 591M معامل | cc-by-nc-4.0 (غير تجاري: للاستعمال الشخصي فقط) | 178k تنزيل | 5 |
| 18 | [hexgrad/Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)  | وسائط | نموذج/بيانات | نطق طبيعي صغير الحجم | - | apache-2.0 | 13734k تنزيل | 5 |
| 19 | [openai/whisper-large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo)  | وسائط | نموذج/بيانات | تفريغ صوت بجودة عالية وسرعة | 809M معامل | mit | 4347k تنزيل | 5 |
| 20 | [pyannote/segmentation-3.0](https://huggingface.co/pyannote/segmentation-3.0)  | وسائط | نموذج/بيانات | كشف الكلام والصمت | - | mit | 4055k تنزيل | 5 |
| 21 | [pyannote/speaker-diarization-3.1](https://huggingface.co/pyannote/speaker-diarization-3.1)  | وسائط | نموذج/بيانات | فصل المتحدثين بالتسجيل | - | mit | 5638k تنزيل | 5 |
| 22 | [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3)  | NLP | نموذج/بيانات | تضمينات متعددة اللغات تفهم العربية | - | mit | 37757k تنزيل | 7 |
| 23 | [BAAI/bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3)  | NLP | نموذج/بيانات | إعادة ترتيب نتائج البحث | 568M معامل | apache-2.0 | 13581k تنزيل | 7 |
| 24 | [CAMeL-Lab/bert-base-arabic-camelbert-mix-sentiment](https://huggingface.co/CAMeL-Lab/bert-base-arabic-camelbert-mix-sentiment)  | NLP | نموذج/بيانات | مشاعر النص العربي | - | apache-2.0 | 101k تنزيل | 7 |
| 25 | [Helsinki-NLP/opus-mt-ar-en](https://huggingface.co/Helsinki-NLP/opus-mt-ar-en)  | NLP | نموذج/بيانات | ترجمة عربي إلى إنجليزي خفيفة | - | apache-2.0 | 97k تنزيل | 7 |
| 26 | [Helsinki-NLP/opus-mt-en-ar](https://huggingface.co/Helsinki-NLP/opus-mt-en-ar)  | NLP | نموذج/بيانات | ترجمة إنجليزي إلى عربي خفيفة | - | apache-2.0 | 13k تنزيل | 7 |
| 27 | [MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7](https://huggingface.co/MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7)  | NLP | نموذج/بيانات | تصنيف بلا تدريب متعدد اللغات | 279M معامل | mit | 683k تنزيل | 7 |
| 28 | [Qwen/Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)  | NLP | نموذج/بيانات | نموذج عام صغير | 4.0B معامل | apache-2.0 | 17144k تنزيل | 7 |
| 29 | [aubmindlab/bert-base-arabertv2](https://huggingface.co/aubmindlab/bert-base-arabertv2)  | NLP | نموذج/بيانات | BERT عربي | 136M معامل | غير مؤكد | 4k تنزيل | 7 |
| 30 | [cardiffnlp/twitter-xlm-roberta-base-sentiment](https://huggingface.co/cardiffnlp/twitter-xlm-roberta-base-sentiment)  | NLP | نموذج/بيانات | مشاعر بلغات كثيرة | - | غير مؤكد | 281k تنزيل | 7 |
| 31 | [cross-encoder/ms-marco-MiniLM-L6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L6-v2)  | NLP | نموذج/بيانات | إعادة ترتيب خفيفة | 23M معامل | apache-2.0 | 50947k تنزيل | 7 |
| 32 | [csebuetnlp/mT5_multilingual_XLSum](https://huggingface.co/csebuetnlp/mT5_multilingual_XLSum)  | NLP | نموذج/بيانات | تلخيص متعدد اللغات | - | غير مؤكد | 80k تنزيل | 7 |
| 33 | [deepset/roberta-base-squad2](https://huggingface.co/deepset/roberta-base-squad2)  | NLP | نموذج/بيانات | استخراج الجواب من نص | 124M معامل | cc-by-4.0 | 327k تنزيل | 7 |
| 34 | [dslim/bert-base-NER](https://huggingface.co/dslim/bert-base-NER)  | NLP | نموذج/بيانات | استخراج أسماء وأماكن | 108M معامل | mit | 1019k تنزيل | 7 |
| 35 | [facebook/bart-large-cnn](https://huggingface.co/facebook/bart-large-cnn)  | NLP | نموذج/بيانات | تلخيص أخبار | 406M معامل | mit | 992k تنزيل | 7 |
| 36 | [facebook/bart-large-mnli](https://huggingface.co/facebook/bart-large-mnli)  | NLP | نموذج/بيانات | تصنيف نصوص بلا تدريب | 407M معامل | mit | 3370k تنزيل | 7 |
| 37 | [facebook/m2m100_418M](https://huggingface.co/facebook/m2m100_418M)  | NLP | نموذج/بيانات | ترجمة متعددة اللغات | - | mit | 216k تنزيل | 7 |
| 38 | [facebook/nllb-200-distilled-600M](https://huggingface.co/facebook/nllb-200-distilled-600M)  | NLP | نموذج/بيانات | ترجمة بين 200 لغة بينها العربية | - | cc-by-nc-4.0 (غير تجاري: للاستعمال الشخصي فقط) | 583k تنزيل | 7 |
| 39 | [intfloat/multilingual-e5-large](https://huggingface.co/intfloat/multilingual-e5-large)  | NLP | نموذج/بيانات | تضمينات متعددة اللغات | 560M معامل | mit | 7915k تنزيل | 7 |
| 40 | [nomic-ai/nomic-embed-text-v1.5](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5)  | NLP | نموذج/بيانات | تضمينات نصوص طويلة | 137M معامل | apache-2.0 | 9593k تنزيل | 7 |
| 41 | [oliverguhr/fullstop-punctuation-multilang-large](https://huggingface.co/oliverguhr/fullstop-punctuation-multilang-large)  | NLP | نموذج/بيانات | إضافة علامات الترقيم للنص | 559M معامل | mit | 671k تنزيل | 7 |
| 42 | [openai/gpt-oss-20b](https://huggingface.co/openai/gpt-oss-20b)  | NLP | نموذج/بيانات | نموذج مفتوح من OpenAI | 20.9B معامل | apache-2.0 | 5555k تنزيل | 7 |
| 43 | [papluca/xlm-roberta-base-language-detection](https://huggingface.co/papluca/xlm-roberta-base-language-detection)  | NLP | نموذج/بيانات | كشف لغة النص | 278M معامل | mit | 108k تنزيل | 7 |
| 44 | [sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)  | NLP | نموذج/بيانات | تضمينات صغيرة وسريعة | 23M معامل | apache-2.0 | 152561k تنزيل | 7 |
| 45 | [sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2)  | NLP | نموذج/بيانات | تشابه جمل بلغات كثيرة | 118M معامل | apache-2.0 | 23611k تنزيل | 7 |
| 46 | [amazon/chronos-bolt-small](https://huggingface.co/amazon/chronos-bolt-small)  | علوم | نموذج/بيانات | توقع السلاسل الزمنية | 48M معامل | apache-2.0 | 1213k تنزيل | 8 |
| 47 | [Falconsai/nsfw_image_detection](https://huggingface.co/Falconsai/nsfw_image_detection)  | أمان | نموذج/بيانات | كشف الصور غير اللائقة | 86M معامل | apache-2.0 | 1411k تنزيل | 10 |
| 48 | [Qwen/Qwen3-Coder-30B-A3B-Instruct](https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct)  | برمجة | نموذج/بيانات | نموذج برمجة مفتوح (يحتاج GPU، عبر API فقط) | 30.5B معامل | apache-2.0 | 1830k تنزيل | 10 |
| 49 | [google-research-datasets/mbpp](https://huggingface.co/datasets/google-research-datasets/mbpp)  | برمجة | نموذج/بيانات | بيانات تقييم الكود (MBPP) | - | cc-by-4.0 | 442k تنزيل | 10 |
| 50 | [openai/openai_humaneval](https://huggingface.co/datasets/openai/openai_humaneval)  | برمجة | نموذج/بيانات | بيانات تقييم الكود (HumanEval) | - | mit | 334k تنزيل | 10 |

## قراران مؤجلان (حُسما في 3.49)
- **moviepy**: مرفوض. مختبر الوسائط (app/medialab.py) يعمل على ffmpeg مباشرة وهو أخف وأوسع؛ moviepy غلاف فوق ffmpeg نفسه بلا مكسب.
- **yt-dlp**: مؤجل بسبب المخاطرة لا التقنية. تنزيل الفيديو من المواقع يخالف شروط خدمة كثير منها (يوتيوب أبرزها)، وإتاحته بشكل عام تعرض الحساب للحظر. نعيد النظر فقط إذا طلب علي استخداما محددا مشروعا (مواده الخاصة، أو مواقع تسمح بالتنزيل صراحة).
