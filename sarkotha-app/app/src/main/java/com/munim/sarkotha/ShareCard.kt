package com.munim.sarkotha

import android.Manifest
import android.content.ClipData
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.Typeface
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.graphics.drawable.toBitmap
import coil.imageLoader
import coil.request.ImageRequest
import coil.request.SuccessResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.util.Calendar

// ------------------------------------------------------------ the share card: a 1080 x 1350 picture of a story

private const val CARD_W = 1080
private const val CARD_H = 1350
private const val PHOTO_MAX = 742 // the photo takes the top 55% ...
private const val PHOTO_MIN = 560 // ... or a little less when the headline is long ...
private const val PHOTO_FLOOR = 440 // ... and down to a third of the card when needed to show the whole summary sentence
private const val PAD = 64f

private val BN_MONTHS = listOf(
    "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন",
    "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
)

/** "১০ ডিসেম্বর" in the phone's own time zone. */
fun bnDate(millis: Long): String {
    if (millis <= 0L) return ""
    val c = Calendar.getInstance().apply { timeInMillis = millis }
    return bn(c.get(Calendar.DAY_OF_MONTH)) + " " + BN_MONTHS[c.get(Calendar.MONTH)]
}

/** The first sentence of the brief (Bangla sentences end with ।). */
fun firstSentence(text: String): String {
    val t = text.trim()
    val end = t.indexOfFirst { it == '।' || it == '?' || it == '!' }
    return if (end in 1 until t.length - 1) t.substring(0, end + 1) else t
}

/** Downloads the story's photo as a plain bitmap (Coil's cache makes this instant if it was already shown). */
suspend fun loadPhoto(context: Context, url: String?): Bitmap? {
    if (url == null) return null
    return try {
        val request = ImageRequest.Builder(context).data(url).allowHardware(false).build()
        val result = context.imageLoader.execute(request)
        (result as? SuccessResult)?.drawable?.toBitmap()
    } catch (e: Exception) {
        null
    }
}

private fun layout(text: String, paint: TextPaint, width: Int, maxLines: Int, spacing: Float = 1.18f): StaticLayout =
    StaticLayout.Builder.obtain(text, 0, text.length, paint, width)
        .setAlignment(Layout.Alignment.ALIGN_NORMAL)
        .setLineSpacing(0f, spacing)
        .setIncludePad(false)
        .setMaxLines(maxLines)
        .setEllipsize(TextUtils.TruncateAt.END)
        .apply {
            // use the Bangla font's own line height, so the vowel signs above and below are never cut
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) setUseLineSpacingFromFallbacks(true)
        }
        .build()

/**
 * Lays out text in at most `maxLines` lines. If it is longer, it is cut after the last WHOLE word that fits,
 * followed by "…" (never in the middle of a word like "প্রে…").
 */
private fun layoutWholeWords(text: String, paint: TextPaint, width: Int, maxLines: Int, spacing: Float): StaticLayout {
    var t = text.trim()
    while (true) {
        val full = layout(t, paint, width, 50, spacing)
        if (full.lineCount <= maxLines) return full
        val shown = t.substring(0, full.getLineEnd(maxLines - 1)).trimEnd().removeSuffix("…").trimEnd()
        val space = shown.lastIndexOf(' ')
        if (space <= 0) return layout(t, paint, width, maxLines, spacing) // one giant word: plain cut
        t = shown.substring(0, space).trimEnd(' ', ',', ';', ':', '-', '—') + "…"
    }
}

private fun drawLayout(canvas: Canvas, l: StaticLayout, x: Float, y: Float) {
    canvas.save()
    canvas.translate(x, y)
    l.draw(canvas)
    canvas.restore()
}

/**
 * Draws the card. `brand` is the chosen colour; the card itself is always white with dark text.
 * The footer names every outlet that reported the story, then whose photo it is and the date.
 * Order of work: the footer and the text are measured first, and the photo gets the space that is left
 * (55% of the card, less for a long headline or summary sentence), so the text never runs into the footer.
 */
fun renderCard(context: Context, s: Story, photo: Bitmap?, brand: Int, withSummary: Boolean): Bitmap {
    val bmp = Bitmap.createBitmap(CARD_W, CARD_H, Bitmap.Config.ARGB_8888)
    val c = Canvas(bmp)
    c.drawColor(android.graphics.Color.WHITE)
    val regular = Typeface.DEFAULT
    val bold = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
    val textW = (CARD_W - 2 * PAD).toInt()

    // --- footer (bottom up): logo with the app name under it, source and date beside it
    val logo = 104f
    val nameSize = 34f
    val footBottom = CARD_H - 44f
    val logoTop = footBottom - nameSize - 10f - logo
    val logoLeft = CARD_W - PAD - logo
    val lineY = logoTop - 30f // thin line above the footer

    // --- measure the text: category tag, headline (up to 3 lines), the first sentence of the brief (always whole)
    val tagH = if (s.categoryName.isNotBlank()) 54f + 22f else 0f
    val summary = if (withSummary) firstSentence(s.summary) else ""
    val sumP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF4A4740.toInt(); typeface = regular; textSize = 36f }
    // the summary sentence is always shown in full: the headline letters get smaller first, then the photo
    var sum: StaticLayout? = if (summary.isNotBlank()) layout(summary, sumP, textW, 50, 1.1f) else null
    fun sumH() = sum?.let { 18f + it.height } ?: 0f
    val headP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF1C1B19.toInt(); typeface = bold }
    fun photoFor(head: StaticLayout) = lineY - 28f - sumH() - head.height - tagH - 44f - 10f
    var size = 60f
    headP.textSize = size
    var head = layout(s.headline, headP, textW, 3, 1.05f)
    while (photoFor(head) < PHOTO_MIN && size > 44f) { // 1) smaller headline letters (60 down to 44)
        size -= 4f
        headP.textSize = size
        head = layout(s.headline, headP, textW, 3, 1.05f)
    }
    // 2) the photo shrinks (55% down to 33% of the card); 3) a very long sentence gets slightly smaller letters
    if (photoFor(head) < PHOTO_FLOOR && summary.isNotBlank()) {
        sumP.textSize = 32f
        sum = layout(summary, sumP, textW, 50, 1.1f)
    }
    // 4) only a sentence far longer than any real brief (over ~400 letters) is cut, at a whole word
    if (photoFor(head) < PHOTO_FLOOR && sum != null) {
        val room = lineY - 28f - head.height - tagH - 44f - 10f - PHOTO_FLOOR - 18f
        val perLine = sum!!.height.toFloat() / sum!!.lineCount
        val fit = maxOf(2, (room / perLine).toInt())
        sum = layoutWholeWords(summary, sumP, textW, fit, 1.1f)
    }
    val photoH = photoFor(head).coerceIn(PHOTO_FLOOR.toFloat(), PHOTO_MAX.toFloat())

    // --- top: the photo, filling its area (or a coloured panel with the category name)
    if (photo != null) {
        val scale = maxOf(CARD_W.toFloat() / photo.width, photoH / photo.height)
        val w = photo.width * scale
        val h = photo.height * scale
        val dst = RectF((CARD_W - w) / 2f, (photoH - h) / 2f, (CARD_W + w) / 2f, (photoH + h) / 2f)
        c.save()
        c.clipRect(0f, 0f, CARD_W.toFloat(), photoH)
        c.drawBitmap(photo, null, dst, Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG))
        c.restore()
    } else {
        val g = Paint().apply {
            shader = LinearGradient(
                0f, 0f, CARD_W.toFloat(), photoH, brand,
                androidx.core.graphics.ColorUtils.blendARGB(brand, android.graphics.Color.WHITE, 0.45f),
                Shader.TileMode.CLAMP,
            )
        }
        c.drawRect(0f, 0f, CARD_W.toFloat(), photoH, g)
        val p = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
            color = 0xE6FFFFFF.toInt(); textSize = 84f; typeface = bold; textAlign = Paint.Align.CENTER
        }
        c.drawText(s.categoryName.ifBlank { "সারকথা" }, CARD_W / 2f, photoH / 2f + 30f, p)
    }
    // a thin band of the chosen colour between photo and text
    c.drawRect(0f, photoH, CARD_W.toFloat(), photoH + 10f, Paint().apply { color = brand })

    // --- text
    var y = photoH + 10f + 44f
    if (s.categoryName.isNotBlank()) {
        val tagP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
            color = android.graphics.Color.WHITE; textSize = 32f; typeface = bold
        }
        val tw = tagP.measureText(s.categoryName)
        val box = RectF(PAD, y, PAD + tw + 44f, y + 54f)
        c.drawRoundRect(box, 27f, 27f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = brand })
        c.drawText(s.categoryName, box.left + 22f, box.bottom - 16f, tagP)
        y = box.bottom + 22f
    }
    drawLayout(c, head, PAD, y)
    sum?.let { l ->
        val sy = y + head.height + 18f
        if (sy + l.height <= lineY - 12f) drawLayout(c, l, PAD, sy) // never over the footer
    }

    // --- footer
    c.drawRect(PAD, lineY, CARD_W - PAD, lineY + 2f, Paint().apply { color = 0xFFE4E0D8.toInt() })
    drawLogo(context, c, RectF(logoLeft, logoTop, logoLeft + logo, logoTop + logo), brand)
    // the app name as in the app's menu: "সার" in dark text, "কথা" in the chosen colour
    val nameP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { textSize = nameSize; typeface = bold }
    val w1 = nameP.measureText("সার")
    val w2 = nameP.measureText("কথা")
    val nameX = logoLeft + logo / 2f - (w1 + w2) / 2f
    nameP.color = 0xFF1C1B19.toInt()
    c.drawText("সার", nameX, footBottom, nameP)
    nameP.color = brand
    c.drawText("কথা", nameX + w1, footBottom, nameP)
    val metaP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF6B675F.toInt(); textSize = 32f; typeface = regular }
    val metaW = (logoLeft - PAD - 24f).toInt()
    // line 1: every outlet that reported it (as many names as fit, then "ও আরও Nটি")
    val names = s.sources.map { it.name.trim() }.filter { it.isNotEmpty() }.distinct()
    var sourcesLine = ""
    for (k in minOf(names.size, 4) downTo 1) {
        val rest = names.size - k
        sourcesLine = "সূত্র: " + names.take(k).joinToString(", ") + (if (rest > 0) " ও আরও ${bn(rest)}টি" else "")
        if (metaP.measureText(sourcesLine) <= metaW) break
    }
    // line 2: whose photo it is, and the date
    val credit = if (photo != null) s.imageCredit?.trim()?.takeIf { it.isNotEmpty() } else null
    val date = bnDate(if (s.publishedAt > 0L) s.publishedAt else s.updatedAt)
    val second = listOfNotNull(credit, date.takeIf { it.isNotEmpty() }).joinToString(" · ")
    val meta = listOf(sourcesLine, second).filter { it.isNotEmpty() }.joinToString("\n")
    val metaL = layout(meta, metaP, metaW, 3, 1.15f)
    drawLayout(c, metaL, PAD, logoTop + (logo + nameSize + 10f - metaL.height) / 2f)
    return bmp
}

/** The app icon: a rounded square in the chosen colour with the সার / কথা drawing on it. */
private fun drawLogo(context: Context, c: Canvas, box: RectF, brand: Int) {
    val r = box.width() * 0.26f
    c.drawRoundRect(box, r, r, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = brand })
    val d = ContextCompat.getDrawable(context, R.drawable.ic_launcher_foreground) ?: return
    // the drawing is made for a 108-unit box of which the middle 72 is shown: draw it 1.5x and clip
    val big = box.width() * 1.5f
    val left = box.centerX() - big / 2f
    val top = box.centerY() - big / 2f
    c.save()
    val clip = android.graphics.Path().apply { addRoundRect(box, r, r, android.graphics.Path.Direction.CW) }
    c.clipPath(clip)
    d.setBounds(left.toInt(), top.toInt(), (left + big).toInt(), (top + big).toInt())
    d.draw(c)
    c.restore()
}

private fun cardFile(context: Context, s: Story): File {
    val dir = File(context.cacheDir, "share").apply { mkdirs() }
    dir.listFiles()?.forEach { if (System.currentTimeMillis() - it.lastModified() > 86_400_000L) it.delete() }
    return File(dir, "sarkotha-" + s.id.filter { it.isLetterOrDigit() }.take(24) + ".jpg")
}

/** Opens the phone's share menu with the card and a short text (headline, link, app name). */
fun shareCard(context: Context, s: Story, card: Bitmap) {
    try {
        val file = cardFile(context, s)
        FileOutputStream(file).use { card.compress(Bitmap.CompressFormat.JPEG, 92, it) }
        val uri = FileProvider.getUriForFile(context, context.packageName + ".files", file)
        val link = s.sources.firstOrNull()?.url.orEmpty()
        val text = buildString {
            append(s.headline)
            if (link.isNotEmpty()) append("\n\nবিস্তারিত: ").append(link)
            append("\n\n— সারকথা অ্যাপে আরও পড়ুন")
        }
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "image/jpeg"
            putExtra(Intent.EXTRA_STREAM, uri)
            putExtra(Intent.EXTRA_TEXT, text)
            clipData = ClipData.newRawUri("", uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(send, "শেয়ার করুন"))
    } catch (e: Exception) {
        Toast.makeText(context, "শেয়ার করা যায়নি", Toast.LENGTH_SHORT).show()
    }
}

/** Saves the card to the phone's gallery, in a "Sarkotha" album. Returns false if it could not. */
fun saveCard(context: Context, s: Story, card: Bitmap): Boolean {
    val name = "sarkotha-" + System.currentTimeMillis() + ".jpg"
    return try {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, name)
                put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
                put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Sarkotha")
                put(MediaStore.Images.Media.IS_PENDING, 1)
            }
            val resolver = context.contentResolver
            val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return false
            resolver.openOutputStream(uri)?.use { card.compress(Bitmap.CompressFormat.JPEG, 95, it) } ?: return false
            values.clear()
            values.put(MediaStore.Images.Media.IS_PENDING, 0)
            resolver.update(uri, values, null, null)
        } else {
            @Suppress("DEPRECATION")
            val dir = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), "Sarkotha")
            dir.mkdirs()
            val file = File(dir, name)
            FileOutputStream(file).use { card.compress(Bitmap.CompressFormat.JPEG, 95, it) }
            android.media.MediaScannerConnection.scanFile(context, arrayOf(file.absolutePath), arrayOf("image/jpeg"), null)
        }
        true
    } catch (e: Exception) {
        false
    }
}

/** Preview of the card with a summary switch, Save and Share. */
@Composable
fun ShareCardDialog(s: Story, onTextShare: () -> Unit, onClose: () -> Unit) {
    val context = LocalContext.current
    val brand = LocalBrand.current.toArgb()
    val colors = MaterialTheme.colorScheme
    val scope = rememberCoroutineScope()
    var withSummary by remember { mutableStateOf(true) }
    var photo by remember { mutableStateOf<Bitmap?>(null) }
    var photoDone by remember { mutableStateOf(false) }
    var card by remember { mutableStateOf<Bitmap?>(null) }

    LaunchedEffect(s.id) {
        photo = loadPhoto(context, s.imageUrl)
        photoDone = true
    }
    LaunchedEffect(photoDone, withSummary, brand) {
        if (!photoDone) return@LaunchedEffect
        card = withContext(Dispatchers.Default) { renderCard(context, s, photo, brand, withSummary) }
    }

    fun save(bmp: Bitmap) {
        scope.launch {
            val ok = withContext(Dispatchers.IO) { saveCard(context, s, bmp) }
            Toast.makeText(
                context,
                if (ok) "গ্যালারিতে সেভ হয়েছে (Sarkotha অ্যালবাম)" else "সেভ করা যায়নি",
                Toast.LENGTH_SHORT,
            ).show()
        }
    }
    // Android 8 and 9 ask for storage permission before saving to the gallery
    val askStorage = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val bmp = card
        if (granted && bmp != null) save(bmp) else if (!granted) {
            Toast.makeText(context, "সেভ করতে স্টোরেজের অনুমতি দরকার", Toast.LENGTH_SHORT).show()
        }
    }

    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(
            color = colors.surface,
            shape = RoundedCornerShape(20.dp),
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 20.dp),
        ) {
            Column(Modifier.padding(16.dp)) {
                Box(
                    Modifier
                        .fillMaxWidth()
                        .aspectRatio(CARD_W / CARD_H.toFloat())
                        .clip(RoundedCornerShape(10.dp))
                        .background(colors.surfaceVariant),
                    contentAlignment = Alignment.Center,
                ) {
                    val bmp = card
                    if (bmp == null) {
                        CircularProgressIndicator()
                    } else {
                        Image(bitmap = bmp.asImageBitmap(), contentDescription = s.headline, modifier = Modifier.fillMaxWidth())
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 10.dp)) {
                    Text("সারাংশ লাইন", style = MaterialTheme.typography.bodyLarge, color = colors.onSurface)
                    Spacer(Modifier.weight(1f))
                    Switch(checked = withSummary, onCheckedChange = { withSummary = it })
                }
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(top = 8.dp)) {
                    OutlinedButton(
                        enabled = card != null,
                        onClick = {
                            val bmp = card ?: return@OutlinedButton
                            val needsPermission = Build.VERSION.SDK_INT < Build.VERSION_CODES.Q &&
                                ContextCompat.checkSelfPermission(context, Manifest.permission.WRITE_EXTERNAL_STORAGE) !=
                                PackageManager.PERMISSION_GRANTED
                            if (needsPermission) askStorage.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE) else save(bmp)
                        },
                        modifier = Modifier.weight(1f),
                    ) { Text("সেভ") }
                    Button(
                        enabled = card != null,
                        onClick = { card?.let { shareCard(context, s, it) } },
                        modifier = Modifier.weight(1f),
                    ) { Text("শেয়ার", fontWeight = FontWeight.SemiBold) }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    TextButton(onClick = onTextShare) { Text("শুধু লেখা শেয়ার") }
                    TextButton(onClick = onClose) { Text("বন্ধ") }
                }
            }
        }
    }
}
