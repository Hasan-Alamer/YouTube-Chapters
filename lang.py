"""لغة البرنامج. الرسائل مكتوبة بالعربي في الكود، وترجمتها الإنجليزية هنا."""

current = "ar"

EN = {
    "الملف غير موجود": "File not found",
    "الصورة تالفة أو نوعها غير مدعوم": "The photo is damaged or its type is not supported",
    "ما فيه فيديو داخل هذا الملف": "There is no video in this file",
    "ما قدرت أقرأ أبعاد الفيديو": "Could not read the video size",
    "الملف فاضي أو تالف": "The file is empty or damaged",
    "مقطع": "Clip",
    "صورة": "Photo",
    "الوصف أطول من حد يوتيوب (5000 بايت). قلل عدد المقاطع أو قصّر الوصف الإضافي.":
        "The description is over YouTube's limit (5000 bytes). Use fewer clips or shorten the extra text.",
    "القرص امتلأ. فضّ مساحة وجرب مرة ثانية.": "The disk is full. Free some space and try again.",
    "فشل الدمج: {why}": "Merging failed: {why}",
    "خطأ غير معروف": "unknown error",
    "المساحة ما تكفي. الدمج يحتاج تقريبا {gb} قيقا فاضية.": "Not enough disk space. Merging needs about {gb} GB free.",
    "تم الدمج": "Merged",
    "أدمج المقاطع (دمج سريع)": "Joining the clips (quick merge)",
    "أتأكد من سلامة الفيديو": "Checking the video",
    "ما قدرت أقرأ الصورة: {name}": "Could not read the photo: {name}",
    "أجهز الملف {i} من {n}": "Preparing file {i} of {n}",
    "أجمع المقاطع في فيديو واحد": "Joining everything into one video",

    "خلصت الحصة اليومية للرفع التلقائي. جرب بكرة أو ارفع عن طريق موقع يوتيوب.":
        "The daily automatic upload quota is used up. Try tomorrow, or upload on the YouTube site.",
    "طلبات كثيرة في وقت قصير. انتظر شوي وجرب مرة ثانية.": "Too many requests. Wait a little and try again.",
    "وصلت حد الرفع اليومي لقناتك على يوتيوب.": "Your channel reached YouTube's daily upload limit.",
    "هذا الحساب ما عنده قناة يوتيوب. أنشئ قناة أول.": "This account has no YouTube channel. Create one first.",
    "خدمة YouTube Data API v3 غير مفعلة في مشروع قوقل حقك.":
        "YouTube Data API v3 is not enabled in your Google Cloud project.",
    "عنوان الفيديو غير مقبول في يوتيوب.": "YouTube did not accept the video title.",
    "وصف الفيديو غير مقبول في يوتيوب.": "YouTube did not accept the description.",
    "يوتيوب رفض الطلب: {why}": "YouTube refused the request: {why}",
    "هذا مو الملف الصحيح. لازم يكون ملف JSON من نوع Desktop app من Google Cloud.":
        "This is not the right file. It must be a Desktop app JSON file from Google Cloud.",
    "اختر حساب أول.": "Choose an account first.",
    "أضف ملف الربط من Google Cloud أول.": "Add the JSON file from Google Cloud first.",
    "تم تسجيل الدخول. ارجع للبرنامج.": "Signed in. Go back to the app.",
    "لازم توافق على كل الصلاحيات المطلوبة عشان يشتغل الرفع.": "Uploading needs all of the requested permissions.",
    "ما اكتمل تسجيل الدخول. جرب مرة ثانية.": "Sign-in was not completed. Try again.",
    "الحساب غير محفوظ. سجل الدخول مرة ثانية.": "This account is not saved. Sign in again.",
    "انتهى تسجيل الدخول لهذا الحساب. سجل الدخول مرة ثانية.": "The sign-in for this account expired. Sign in again.",
    "أبدأ الرفع": "Starting the upload",
    "ما قدرت أتصل بيوتيوب. تأكد من النت.": "Could not reach YouTube. Check your connection.",
    "تم الرفع": "Uploaded",
    "أرفع الفيديو": "Uploading the video",
    "انقطع الاتصال أكثر من مرة. تأكد من النت وجرب مرة ثانية.":
        "The connection dropped several times. Check it and try again.",
    "انقطع الاتصال، أحاول أكمل من نفس المكان": "Connection lost, trying to continue from the same point",

    "هذا مو فيديو ولا صورة": "Not a video or a photo",
    "المجموع أطول من 12 ساعة، وهذا حد يوتيوب. شيل بعض المقاطع وارفعها في فيديو ثاني.":
        "The total is over 12 hours, which is YouTube's limit. Move some clips to another video.",
    "يوتيوب ما يعرض الأجزاء إلا إذا كانت 3 أو أكثر، وكل جزء 10 ثواني أو أكثر.":
        "YouTube shows chapters only when there are 3 or more, each at least 10 seconds long.",
    "الصور القصيرة تطلع داخل الجزء اللي جنبها، لأن يوتيوب ما يقبل جزء أقل من 10 ثواني.":
        "Short photos appear inside the chapter next to them, because YouTube needs at least 10 seconds per chapter.",
    "المقاطع الأقصر من 10 ثواني انضمت للجزء اللي جنبها، لأن يوتيوب ما يقبلها لحالها.":
        "Clips under 10 seconds were joined to the chapter next to them, because YouTube does not accept them alone.",
    "قصّرت العناوين في الوصف عشان ما يتعدى حد يوتيوب.":
        "Chapter names were shortened to fit YouTube's description limit.",
    "فيه صور أكبر من 4K. بتطلع كاملة بدون قص، بس بدقة 4K لأنها أعلى دقة في البرنامج.":
        "Some photos are larger than 4K. They are shown whole, not cropped, at 4K, the highest resolution here.",
    "فيه مقطع أكبر من حد البرنامج (4K)، فبينصغر شوي. إذا تبيه بمقاسه الأصلي ارفعه لحاله.":
        "One clip is larger than 4K, so it will be scaled down. Upload it alone to keep its original size.",
    "فيه مقاطع HDR مع مقاطع مختلفة عنها، فبتتحول للألوان العادية (SDR). إذا تبي تحافظ على HDR ادمجها لحالها.":
        "HDR clips are mixed with different clips, so they become standard colour (SDR). Merge them alone to keep HDR.",
    "صار خطأ غير متوقع: {why}": "Unexpected error: {why}",
    "أضف مقاطع واكتب عنوان الفيديو أول.": "Add clips and enter a video title first.",
    "الملف مو في مكانه: {name}. شوف سلة المحذوفات، أو أضفه من مكانه الجديد.":
        "This file is no longer in its folder: {name}. Check the Recycle Bin, or add it from its new place.",
    "ما فيه برنامج في ويندوز يفتح هذا الملف: {name}": "Windows has no app to open this file: {name}",
    "اختر الخصوصية وهل الفيديو للأطفال أول.": "Choose the visibility and answer the kids question first.",
    "ملف الفيديو المدموج غير موجود. ارجع وادمج مرة ثانية.": "The merged video file is missing. Go back and merge again.",
    "دمج ورفع المقاطع": "Merge and Upload Videos",
    "فيه عملية شغالة. إذا قفلت البرنامج بتوقف. تقفله؟": "A task is running and will stop if you close the app. Close it?",
}


def t(text, **values):
    if current == "en":
        text = EN[text]
    return text.format(**values) if values else text
