package com.munim.sarkotha

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.pager.PagerDefaults
import androidx.compose.foundation.pager.VerticalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.rememberDrawerState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.viewmodel.compose.viewModel
import coil.compose.AsyncImage
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            SarkothaTheme {
                NewsScreen()
            }
        }
    }
}

// ------------------------------------------------------------ helpers

private const val BN_DIGITS = "০১২৩৪৫৬৭৮৯"

fun bn(n: Long): String = n.toString().map { if (it in '0'..'9') BN_DIGITS[it - '0'] else it }.joinToString("")

fun bn(n: Int): String = bn(n.toLong())

fun bnVersion(v: String): String = v.map { if (it in '0'..'9') BN_DIGITS[it - '0'] else it }.joinToString("")

fun timeAgo(millis: Long, now: Long = System.currentTimeMillis()): String {
    if (millis <= 0L) return ""
    val minutes = maxOf(1L, (now - millis) / 60_000L)
    return when {
        minutes < 60 -> "${bn(minutes)} মিনিট আগে"
        minutes < 60 * 24 -> "${bn(minutes / 60)} ঘণ্টা আগে"
        else -> "${bn(minutes / (60 * 24))} দিন আগে"
    }
}

fun openUrl(context: Context, url: String) {
    val uri = Uri.parse(url)
    try {
        CustomTabsIntent.Builder().setShowTitle(true).build().launchUrl(context, uri)
    } catch (e: ActivityNotFoundException) {
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, uri))
        } catch (ignored: Exception) {
        }
    }
}

fun shareStory(context: Context, s: Story) {
    val link = s.sources.firstOrNull()?.url.orEmpty()
    val text = buildString {
        append(s.headline).append("\n\n").append(s.summary)
        if (link.isNotEmpty()) append("\n\nবিস্তারিত: ").append(link)
        append("\n\n— সারকথা")
    }
    val send = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_TEXT, text)
    }
    context.startActivity(Intent.createChooser(send, "শেয়ার করুন"))
}

// ------------------------------------------------------------ screen: one story per page, swipe up for the next

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun NewsScreen(vm: NewsViewModel = viewModel()) {
    val state by vm.state.collectAsState()
    val context = LocalContext.current
    val feed = state.feed
    val drawerState = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()

    val usedCategories = remember(feed) {
        if (feed == null) {
            emptyList()
        } else {
            val used = feed.stories.map { it.category }.toSet()
            feed.categories.filter { it.id in used }
        }
    }
    val stories = remember(feed, state.category, state.sortLatest) {
        val list = feed?.stories?.filter { state.category == ALL || it.category == state.category } ?: emptyList()
        if (state.sortLatest) {
            list.sortedByDescending { if (it.publishedAt > 0L) it.publishedAt else it.updatedAt }
        } else {
            list.sortedByDescending { it.score }
        }
    }
    val pagerState = rememberPagerState(pageCount = { stories.size + 1 }) // +1: the "that's all" page

    LaunchedEffect(state.category, state.sortLatest) {
        pagerState.scrollToPage(0)
    }

    BackHandler(enabled = drawerState.isOpen) { scope.launch { drawerState.close() } }

    ModalNavigationDrawer(
        drawerState = drawerState,
        gesturesEnabled = drawerState.isOpen, // no side swipe while reading: it would fight the story swipe
        drawerContent = {
            ModalDrawerSheet {
                MenuList(
                    categories = usedCategories,
                    counts = feed?.stories?.groupingBy { it.category }?.eachCount() ?: emptyMap(),
                    total = feed?.stories?.size ?: 0,
                    selected = state.category,
                    sortLatest = state.sortLatest,
                    generatedAt = feed?.generatedAt ?: 0L,
                    onCategory = { vm.selectCategory(it); scope.launch { drawerState.close() } },
                    onSort = { latest ->
                        if (latest != state.sortLatest) vm.toggleSort()
                        scope.launch { drawerState.close() }
                    },
                )
            }
        },
    ) {
    Box(
        Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background),
    ) {
        when {
            feed == null && state.refreshing -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            feed == null -> RetryBox(vm::refresh)
            else -> VerticalPager(
                state = pagerState,
                modifier = Modifier.fillMaxSize(),
                beyondViewportPageCount = 1, // the next story (and its photo) is ready before you swipe
                // a short swipe is enough: past 15% of the screen, it moves to the next story
                flingBehavior = PagerDefaults.flingBehavior(state = pagerState, snapPositionalThreshold = 0.15f),
                key = { page -> stories.getOrNull(page)?.id ?: "end" },
            ) { page ->
                val story = stories.getOrNull(page)
                if (story != null) {
                    StoryPage(
                        s = story,
                        onOpen = { url -> openUrl(context, url) },
                        onShare = { shareStory(context, story) },
                    )
                } else {
                    EndPage(empty = stories.isEmpty())
                }
            }
        }

        // fixed buttons over the photo
        Column(
            Modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 14.dp, vertical = 8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                RoundButton(Icons.Filled.Menu, "বিভাগ ও সাজানো") { scope.launch { drawerState.open() } }
                Spacer(Modifier.weight(1f))
                if (stories.isNotEmpty()) {
                    val shown = minOf(pagerState.currentPage + 1, stories.size)
                    Pill(bn(shown) + " / " + bn(stories.size))
                    Spacer(Modifier.weight(1f))
                }
                RoundButton(Icons.Filled.Refresh, "রিফ্রেশ", enabled = !state.refreshing) { vm.refresh() }
            }
            val newVersion = state.newVersion
            if (newVersion != null) {
                Banner(
                    "সারকথার নতুন সংস্করণ (" + bnVersion(newVersion) + ") এসেছে। ডাউনলোড করতে চাপুন।",
                    strong = true,
                ) { openUrl(context, APK_URL) }
            }
            val error = state.error
            if (error != null) Banner(error, strong = false) {}
            if (state.refreshing && feed != null) Banner("নতুন খবর আনা হচ্ছে…", strong = false) {}
        }
    }

    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StoryPage(s: Story, onOpen: (String) -> Unit, onShare: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val imageHeight = maxHeight * 0.40f
        val overlap = 22.dp

        // photo (or a plain coloured panel when there is none)
        Box(
            Modifier
                .fillMaxWidth()
                .height(imageHeight)
                .clickable(enabled = s.sources.isNotEmpty()) { s.sources.firstOrNull()?.let { onOpen(it.url) } },
        ) {
            var imageFailed by remember(s.id) { mutableStateOf(false) }
            if (s.imageUrl != null && !imageFailed) {
                // the whole photo is shown (nothing cut off); the empty space around it is a blurred copy
                AsyncImage(
                    model = s.imageUrl,
                    contentDescription = null,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxSize()
                        .background(Color(0xFF1C1B19))
                        .blur(28.dp),
                )
                Box(
                    Modifier
                        .fillMaxSize()
                        .background(Color.Black.copy(alpha = 0.35f)),
                )
                AsyncImage(
                    model = s.imageUrl,
                    contentDescription = s.headline,
                    contentScale = ContentScale.Fit,
                    onError = { imageFailed = true },
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(bottom = overlap),
                )
            } else {
                Box(
                    Modifier
                        .fillMaxSize()
                        .background(Brush.linearGradient(listOf(colors.primary, colors.primaryContainer))),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        s.categoryName.ifBlank { "সারকথা" },
                        style = type.headlineMedium,
                        fontWeight = FontWeight.Bold,
                        color = Color.White.copy(alpha = 0.85f),
                    )
                }
            }
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .align(Alignment.BottomStart)
                    .fillMaxWidth()
                    .padding(start = 16.dp, end = 16.dp, bottom = overlap + 10.dp),
            ) {
                if (s.categoryName.isNotBlank()) Pill(s.categoryName)
                Spacer(Modifier.weight(1f))
                RoundButton(Icons.Filled.Share, "শেয়ার", onClick = onShare)
            }
        }

        // the text sheet, overlapping the photo a little
        Surface(
            color = colors.surface,
            shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp),
            modifier = Modifier
                .fillMaxSize()
                .padding(top = imageHeight - overlap),
        ) {
            Column(
                Modifier
                    .fillMaxSize()
                    .navigationBarsPadding()
                    .padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 16.dp),
            ) {
                Text(
                    s.headline,
                    style = type.titleLarge.copy(fontWeight = FontWeight.Bold, fontSize = 21.sp, lineHeight = 30.sp),
                    color = colors.onSurface,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.clickable(enabled = s.sources.isNotEmpty()) {
                        s.sources.firstOrNull()?.let { onOpen(it.url) }
                    },
                )
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 8.dp, bottom = 10.dp)) {
                    val first = s.sources.firstOrNull()
                    if (first != null) {
                        Surface(
                            color = colors.primaryContainer,
                            shape = RoundedCornerShape(50),
                            modifier = Modifier
                                .clip(RoundedCornerShape(50))
                                .clickable { onOpen(first.url) },
                        ) {
                            Text(
                                first.name,
                                style = type.labelMedium,
                                fontWeight = FontWeight.SemiBold,
                                color = colors.onPrimaryContainer,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 3.dp),
                            )
                        }
                    }
                    val meta = buildString {
                        append(timeAgo(if (s.publishedAt > 0L) s.publishedAt else s.updatedAt))
                        if (s.coverage > 1) append(" · ${bn(s.coverage)}টি সংবাদমাধ্যমে")
                    }
                    Text(meta, style = type.labelMedium, color = colors.onSurfaceVariant, modifier = Modifier.padding(start = 8.dp))
                }
                var textSize by remember(s.id) { mutableStateOf(17f) }
                Text(
                    s.summary,
                    style = type.bodyLarge.copy(fontSize = textSize.sp, lineHeight = (textSize * 1.62f).sp),
                    color = colors.onSurface,
                    overflow = TextOverflow.Ellipsis,
                    onTextLayout = { r -> if (r.hasVisualOverflow && textSize > 12.5f) textSize -= 0.75f },
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                )
                HorizontalDivider(Modifier.padding(top = 14.dp, bottom = 4.dp), color = colors.surfaceVariant)
                FlowRow {
                    Text(
                        "বিস্তারিত:",
                        style = type.labelLarge,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.padding(vertical = 6.dp).padding(end = 2.dp),
                    )
                    s.sources.forEach { src ->
                        Text(
                            src.name + " ↗",
                            style = type.labelLarge,
                            color = colors.primary,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .clickable { onOpen(src.url) }
                                .padding(horizontal = 6.dp, vertical = 6.dp),
                        )
                    }
                }
                Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    val credit = s.imageCredit
                    if (credit != null && s.imageUrl != null) {
                        Text(credit, style = type.labelSmall, color = colors.onSurfaceVariant, modifier = Modifier.weight(1f))
                    } else {
                        Spacer(Modifier.weight(1f))
                    }
                    Text(
                        "সংক্ষেপ: সারকথা",
                        style = type.labelSmall,
                        fontWeight = FontWeight.SemiBold,
                        color = colors.onSurfaceVariant,
                    )
                }
            }
        }
    }
}

@Composable
private fun EndPage(empty: Boolean) {
    Box(
        Modifier
            .fillMaxSize()
            .padding(32.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = buildAnnotatedString {
                    append("সার")
                    withStyle(SpanStyle(color = MaterialTheme.colorScheme.primary)) { append("কথা") }
                },
                style = MaterialTheme.typography.headlineMedium,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Text(
                if (empty) "এই বিভাগে এখন কোনো খবর নেই।" else "আপাতত এই পর্যন্ত। নতুন খবর প্রতি ৩০ মিনিটে আসে।",
                style = MaterialTheme.typography.bodyLarge,
                color = MaterialTheme.colorScheme.onBackground,
                textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = 12.dp),
            )
            Text(
                "সংস্করণ " + bnVersion(BuildConfig.VERSION_NAME),
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(top = 20.dp),
            )
        }
    }
}

@Composable
private fun MenuList(
    categories: List<Category>,
    counts: Map<String, Int>,
    total: Int,
    selected: String,
    sortLatest: Boolean,
    generatedAt: Long,
    onCategory: (String) -> Unit,
    onSort: (Boolean) -> Unit,
) {
    val type = MaterialTheme.typography
    val colors = MaterialTheme.colorScheme
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 12.dp, vertical = 12.dp),
    ) {
        Text(
            text = buildAnnotatedString {
                append("সার")
                withStyle(SpanStyle(color = colors.primary)) { append("কথা") }
            },
            style = type.headlineSmall,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(start = 16.dp, top = 4.dp, bottom = 12.dp),
        )
        SectionTitle("সাজানো")
        MenuRow("সর্বশেষ খবর আগে", sortLatest, null) { onSort(true) }
        MenuRow("গুরুত্বপূর্ণ খবর আগে", !sortLatest, null) { onSort(false) }
        HorizontalDivider(Modifier.padding(vertical = 10.dp), color = colors.surfaceVariant)
        SectionTitle("বিভাগ")
        MenuRow("সব খবর", selected == ALL, total) { onCategory(ALL) }
        categories.forEach { c ->
            MenuRow(c.name, c.id == selected, counts[c.id] ?: 0) { onCategory(c.id) }
        }
        if (generatedAt > 0L) {
            Text(
                "হালনাগাদ " + timeAgo(generatedAt) + " · সংস্করণ " + bnVersion(BuildConfig.VERSION_NAME),
                style = type.labelSmall,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(start = 16.dp, top = 16.dp),
            )
        }
    }
}

@Composable
private fun SectionTitle(text: String) {
    Text(
        text,
        style = MaterialTheme.typography.labelLarge,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 16.dp, top = 4.dp, bottom = 4.dp),
    )
}

@Composable
private fun MenuRow(label: String, selected: Boolean, count: Int?, onClick: () -> Unit) {
    NavigationDrawerItem(
        label = { Text(label, fontSize = 16.sp, fontWeight = if (selected) FontWeight.Bold else FontWeight.Normal) },
        selected = selected,
        onClick = onClick,
        badge = if (count != null) {
            { Text(bn(count), style = MaterialTheme.typography.labelMedium) }
        } else {
            null
        },
    )
}

/** White round button, readable on top of any photo. */
@Composable
private fun RoundButton(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    Surface(
        color = Color.White.copy(alpha = 0.9f),
        shape = CircleShape,
        shadowElevation = 2.dp,
        modifier = Modifier
            .size(42.dp)
            .clip(CircleShape)
            .clickable(enabled = enabled, onClick = onClick),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Icon(icon, contentDescription = label, tint = Color(0xFF1C1B19), modifier = Modifier.size(22.dp))
        }
    }
}

/** Small white label on top of a photo. */
@Composable
private fun Pill(text: String) {
    Surface(color = Color.White.copy(alpha = 0.92f), shape = RoundedCornerShape(50), shadowElevation = 2.dp) {
        Text(
            text,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.SemiBold,
            color = Color(0xFF1C1B19),
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 5.dp),
        )
    }
}

@Composable
private fun Banner(text: String, strong: Boolean, onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    Surface(
        color = if (strong) colors.primary else colors.primaryContainer,
        shape = RoundedCornerShape(12.dp),
        shadowElevation = 2.dp,
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 8.dp)
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onClick),
    ) {
        Text(
            text,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = if (strong) FontWeight.SemiBold else FontWeight.Normal,
            color = if (strong) colors.onPrimary else colors.onPrimaryContainer,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 10.dp),
        )
    }
}

@Composable
private fun RetryBox(onRetry: () -> Unit) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                "খবর লোড করা যায়নি।",
                style = MaterialTheme.typography.titleMedium,
                color = MaterialTheme.colorScheme.onBackground,
            )
            Button(onClick = onRetry, modifier = Modifier.padding(top = 12.dp)) {
                Text("আবার চেষ্টা করুন")
            }
        }
    }
}
