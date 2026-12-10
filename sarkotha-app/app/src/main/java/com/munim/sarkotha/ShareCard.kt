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
private const val PHOTO_MIN = 560 // ... or a little less when the headline is long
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

private fun drawLayout(canvas: Canvas, l: StaticLayout, x: Float, y: Float) {
    canvas.save()
    canvas.translate(x, y)
    l.draw(canvas)
    canvas.restore()
}

/**
 * Draws the card. `brand` is the chosen colour; the card itself is always white with dark text.
 * Order of work: the footer and the text are measured first, and the photo gets the space that is left
 * (55% of the card, a little less for a long headline), so the text never runs into the footer.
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

    // --- measure the text: category tag, headline (up to 3 lines), one sentence of the brief (up to 2 lines)
    val tagH = if (s.categoryName.isNotBlank()) 54f + 22f else 0f
    val summary = if (withSummary) firstSentence(s.summary) else ""
    val sumP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF4A4740.toInt(); typeface = regular; textSize = 36f }
    val sum: StaticLayout? = if (summary.isNotBlank()) layout(summary, sumP, textW, 2, 1.1f) else null
    val sumH = if (sum != null) 18f + sum.height else 0f
    val headP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF1C1B19.toInt(); typeface = bold }
    fun photoFor(head: StaticLayout) = lineY - 28f - sumH - head.height - tagH - 44f - 10f
    var size = 60f
    headP.textSize = size
    var head = layout(s.headline, headP, textW, 3, 1.05f)
    while (photoFor(head) < PHOTO_MIN && size > 44f) { // long headline: smaller letters first
        size -= 4f
        headP.textSize = size
        head = layout(s.headline, headP, textW, 3, 1.05f)
    }
    val photoH = photoFor(head).coerceIn(PHOTO_MIN.toFloat(), PHOTO_MAX.toFloat()) // then a smaller photo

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
        // the photo credit stays on the photo: the outlet's name travels with its picture
        val credit = s.imageCredit ?: s.sources.firstOrNull()?.name?.let { "ছবি: $it" }
        if (!credit.isNullOrBlank()) {
            val p = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
                color = android.graphics.Color.WHITE; textSize = 30f; typeface = regular
            }
            val text = TextUtils.ellipsize(credit, p, CARD_W * 0.6f, TextUtils.TruncateAt.END).toString()
            val tw = p.measureText(text)
            val right = CARD_W - PAD + 24f
            val box = RectF(right - tw - 44f, photoH - 84f, right, photoH - 30f)
            c.drawRoundRect(box, 27f, 27f, Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0x99000000.toInt() })
            c.drawText(text, box.left + 22f, box.bottom - 17f, p)
        }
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
    if (sum != null) {
        val sy = y + head.height + 18f
        if (sy + sum.height <= lineY - 12f) drawLayout(c, sum, PAD, sy) // never over the footer
    }

    // --- footer
    c.drawRect(PAD, lineY, CARD_W - PAD, lineY + 2f, Paint().apply { color = 0xFFE4E0D8.toInt() })
    drawLogo(context, c, RectF(logoLeft, logoTop, logoLeft + logo, logoTop + logo), brand)
    val nameP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFF1C1B19.toInt(); textSize = nameSize; typeface = bold; textAlign = Paint.Align.CENTER
    }
    c.drawText("সারকথা", logoLeft + logo / 2f, footBottom, nameP)
    val metaP = TextPaint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF6B675F.toInt(); textSize = 32f; typeface = regular }
    val meta = buildString {
        s.sources.firstOrNull()?.name?.let { append("সূত্র: ").append(it) }
        val d = bnDate(if (s.publishedAt > 0L) s.publishedAt else s.updatedAt)
        if (d.isNotEmpty()) append(if (isEmpty()) d else " · $d")
    }
    val metaL = layout(meta, metaP, (logoLeft - PAD - 24f).toInt(), 2)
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
