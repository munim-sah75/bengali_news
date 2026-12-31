package com.munim.sarkotha

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.interaction.collectIsDraggedAsState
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
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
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
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Share
import androidx.compose.material3.AlertDialog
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
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.rememberDrawerState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.width
import androidx.compose.ui.graphics.luminance
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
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
import kotlin.math.abs

class MainActivity : ComponentActivity() {
    private val vm: NewsViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        val splash = installSplashScreen()
        super.onCreate(savedInstanceState)
        // the logo stays at least 0.99 s, and up to 1.5 s while the very first news is still loading
        val shownAt = System.currentTimeMillis()
        splash.setKeepOnScreenCondition {
            val elapsed = System.currentTimeMillis() - shownAt
            elapsed < 990 || (vm.state.value.feed == null && elapsed < 1500)
        }
        enableEdgeToEdge()
        setContent {
            val state by vm.state.collectAsState()
            val dark = isDark(state.themeMode)
            DisposableEffect(dark) {
                // status bar and navigation bar icons readable in the chosen theme
                val clear = android.graphics.Color.TRANSPARENT
                val style = if (dark) SystemBarStyle.dark(clear) else SystemBarStyle.light(clear, clear)
                enableEdgeToEdge(statusBarStyle = style, navigationBarStyle = style)
                onDispose {}
            }
            SarkothaTheme(state.themeMode, state.accent) {
                NewsScreen(vm)
            }
        }
    }

    override fun onStart() {
        super.onStart()
        vm.onShown()
    }

    override fun onStop() {
        super.onStop()
        vm.onHidden()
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
    var showSettings by rememberSaveable { mutableStateOf(false) }
    var showWhatsNew by rememberSaveable { mutableStateOf(false) }
    var sharing by remember { mutableStateOf<Story?>(null) } // the story whose share card is open
    var archiving by remember { mutableStateOf<Story?>(null) } // the story whose archive choices are open
    var showSearch by rememberSaveable { mutableStateOf(false) }
    var viewing by remember { mutableStateOf<Story?>(null) }   // a story opened from the search results
    val scope = rememberCoroutineScope()

    val usedCategories = remember(feed) {
        if (feed == null) {
            emptyList()
        } else {
            val used = feed.stories.map { it.category }.toSet()
            feed.categories.filter { it.id in used }
        }
    }
    val stories = remember(feed, state.category, state.sort) {
        val list = feed?.stories?.filter { state.category == ALL || it.category == state.category } ?: emptyList()
        when (state.sort) {
            SORT_TOP -> list.sortedByDescending { it.score }
            SORT_OLDEST -> list.sortedBy { if (it.publishedAt > 0L) it.publishedAt else it.updatedAt }  // 0.0.7
            else -> list.sortedByDescending { if (it.publishedAt > 0L) it.publishedAt else it.updatedAt }
        }
    }
    val pagerState = rememberPagerState(pageCount = { stories.size + 1 }) // +1: the "that's all" page

    // ---- 0.0.7: leaving সব খবর for a category or আজকের খেলা keeps the reader's story; coming back returns to it
    val listKey = state.category + "|" + state.sort
    var shownKey by rememberSaveable { mutableStateOf(listKey) }    // the list that was last on screen
    var leftId by rememberSaveable { mutableStateOf<String?>(null) }  // the story left in সব খবর, and its place
    var leftPlace by rememberSaveable { mutableIntStateOf(0) }
    var jumping by rememberSaveable { mutableStateOf(false) }         // the "which number?" box is open
    var jumpReturn by remember { mutableStateOf<JumpReturn?>(null) } // after a jump: the way back, for 3 swipes

    // ---- start from the newest story; offer a button back to where the reader was
    val prefs = remember { context.getSharedPreferences("reading", Context.MODE_PRIVATE) }
    var quakeClosed by remember { mutableStateOf(prefs.getLong("quake_closed", 0L)) } // closed with ×: not shown again
    val lastReadAtStart = remember { prefs.getString("last_read", null) } // from the previous visit
    var resumeId by rememberSaveable { mutableStateOf<String?>(null) }  // the story to go back to
    var handledTop by rememberSaveable { mutableIntStateOf(0) }         // so turning the phone does not jump
    var pendingTop by remember { mutableStateOf(false) }        // new stories may still arrive on top
    LaunchedEffect(listKey) {
        if (listKey == shownKey) return@LaunchedEffect
        val back = state.category == ALL && shownKey.substringBefore("|") != ALL
        shownKey = listKey
        jumpReturn = null
        pendingTop = false
        if (state.category != KHELA) {
            pagerState.scrollToPage(if (back) placeOf(stories.map { it.id }, leftId, leftPlace) else 0)
        }
    }
    val dragged by pagerState.interactionSource.collectIsDraggedAsState()
    LaunchedEffect(dragged) {
        if (dragged) pendingTop = false // the reader is moving: never pull them back up
    }
    LaunchedEffect(state.topRequest) {
        if (state.topRequest <= handledTop) return@LaunchedEffect
        val firstTime = handledTop == 0
        handledTop = state.topRequest
        jumpReturn = null
        val page = pagerState.currentPage
        val here = stories.getOrNull(page)?.id
        when {
            page >= 2 && here != null -> resumeId = here                  // refresh or coming back: from here
            firstTime && resumeId == null -> resumeId = lastReadAtStart   // app just opened
        }
        pagerState.scrollToPage(0)
        pendingTop = true
    }
    LaunchedEffect(feed) {
        if (pendingTop) pagerState.scrollToPage(0) // fresh news arrived: the newest story is now first
    }
    LaunchedEffect(pagerState.currentPage) {
        if (pagerState.currentPage >= 3) resumeId = null // 3 swipes in: the reader has moved on
    }
    LaunchedEffect(pagerState.settledPage, stories) {
        val id = stories.getOrNull(pagerState.settledPage)?.id
        if (id != null && resumeId == null) prefs.edit().putString("last_read", id).apply()
    }
    LaunchedEffect(pagerState.settledPage, stories) {
        val id = stories.getOrNull(pagerState.settledPage)?.id ?: "end"
        jumpReturn = jumpReturn?.on(id) // counts swipes; null after the third
    }
    val resumeIndex = resumeId?.let { id -> stories.indexOfFirst { it.id == id } } ?: -1

    // back from a category or আজকের খেলা goes to সব খবর; only from there does back close the app
    BackHandler(enabled = state.category != ALL) { vm.selectCategory(ALL) }
    BackHandler(enabled = drawerState.isOpen && !showSettings) { scope.launch { drawerState.close() } }

    Box(Modifier.fillMaxSize()) {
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
                    sort = state.sort,
                    generatedAt = feed?.generatedAt ?: 0L,
                    onCategory = {
                        if (state.category == ALL && it != ALL) {
                            leftPlace = pagerState.currentPage
                            leftId = stories.getOrNull(leftPlace)?.id
                        }
                        vm.selectCategory(it)
                        scope.launch { drawerState.close() }
                    },
                    onSort = { mode ->
                        if (mode != state.sort) vm.setSort(mode)
                        scope.launch { drawerState.close() }
                    },
                    onSettings = {
                        showSettings = true
                        scope.launch { drawerState.close() }
                    },
                    khelaCount = feed?.khela?.items?.size ?: 0,
                    onSearch = {
                        showSearch = true
                        scope.launch { drawerState.close() }
                    },
                )
            }
        },
    ) {
    Box(
        Modifier
            .fillMaxSize()
            .background(MaterialTheme.colorScheme.background)
            .pointerInput(Unit) {
                // A swipe to the right that is mostly sideways (at least twice as far sideways as up or down, so
                // within about 25 degrees of flat) opens the menu. Anything steeper is a story swipe, as before.
                val slop = viewConfiguration.touchSlop
                val openAt = 56.dp.toPx()
                awaitEachGesture {
                    val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                    var dx = 0f
                    var dy = 0f
                    var mine = false
                    while (true) {
                        val event = awaitPointerEvent(PointerEventPass.Initial)
                        val change = event.changes.firstOrNull { it.id == down.id } ?: break
                        if (!change.pressed) break
                        val d = change.positionChange()
                        dx += d.x
                        dy += d.y
                        if (!mine) {
                            if (abs(dx) < slop && abs(dy) < slop) continue
                            if (dx > 0f && dx > 2f * abs(dy)) mine = true else break
                        }
                        change.consume() // ours now: the story list does not move
                        if (2f * abs(dy) > dx) break
                        if (dx > openAt) {
                            scope.launch { drawerState.open() }
                            break
                        }
                    }
                }
            },
    ) {
        when {
            feed == null && state.refreshing -> CircularProgressIndicator(Modifier.align(Alignment.Center))
            feed == null -> RetryBox(vm::refresh)
            state.category == KHELA -> KhelaScreen(feed?.khela, onOpen = { url -> openUrl(context, url) })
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
                        onShare = { sharing = story },
                        onArchive = { archiving = story },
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
                    CounterPill(bn(shown) + " / " + bn(stories.size)) { jumping = true }
                    Spacer(Modifier.weight(1f))
                }
                RoundButton(Icons.Filled.Search, "খুঁজুন") { showSearch = true }
                Spacer(Modifier.width(10.dp))
                RoundButton(Icons.Filled.Refresh, "রিফ্রেশ", enabled = !state.refreshing) { vm.refresh() }
            }
            val now = System.currentTimeMillis()
            val quake = if (state.category == KHELA) null else quakeToShow(state.quakes, quakeClosed, now)
            if (quake != null) {
                QuakeBanner(
                    q = quake,
                    stronger = strongerBefore(state.quakes, quake, now),
                    now = now,
                    onOpen = { if (quake.url.startsWith("https://")) openUrl(context, quake.url) },
                    onClose = {
                        quakeClosed = quake.time
                        prefs.edit().putLong("quake_closed", quake.time).apply()
                    },
                )
            }
            val newVersion = state.newVersion
            if (newVersion != null) {
                Banner(
                    "সারকথার নতুন সংস্করণ (" + bnVersion(newVersion) + ") এসেছে। কী নতুন দেখতে চাপুন।",
                    strong = true,
                ) { showWhatsNew = true }
            }
            if (resumeIndex >= 2 && pagerState.currentPage < 3) {
                Banner(
                    "↩ আগের পড়া খবরে ফিরে যান (" + bn(resumeIndex + 1) + " / " + bn(stories.size) + ")",
                    strong = true,
                ) {
                    val target = resumeIndex
                    resumeId = null
                    pendingTop = false
                    scope.launch { pagerState.scrollToPage(target) }
                }
            }
            val jumped = jumpReturn
            val leftAt = if (jumped == null) -1 else stories.indexOfFirst { it.id == jumped.leftId }
            if (leftAt >= 0) {
                Banner("↩ " + bn(leftAt + 1) + " নম্বরে ফিরে যান", strong = true) {
                    jumpReturn = null
                    scope.launch { pagerState.scrollToPage(leftAt) }
                }
            }
            val error = state.error
            if (error != null) Banner(error, strong = false) {}
            if (state.refreshing && feed != null) Banner("নতুন খবর আনা হচ্ছে…", strong = false) {}
        }
    }

    }

    if (jumping && stories.isNotEmpty()) {
        JumpDialog(
            current = minOf(pagerState.currentPage + 1, stories.size),
            count = stories.size,
            onGo = { page ->
                jumping = false
                val from = stories[minOf(pagerState.currentPage, stories.size - 1)].id
                val to = stories[page].id
                if (from != to) {
                    jumpReturn = JumpReturn(leftId = from, atId = to)
                    resumeId = null
                    pendingTop = false
                    scope.launch { pagerState.scrollToPage(page) }
                }
            },
            onClose = { jumping = false },
        )
    }

    val update = state.newVersion
    if (showWhatsNew && update != null) {
        AlertDialog(
            onDismissRequest = { showWhatsNew = false },
            title = { Text("নতুন সংস্করণ " + bnVersion(update), fontWeight = FontWeight.Bold) },
            text = {
                Column(Modifier.heightIn(max = 380.dp).verticalScroll(rememberScrollState())) {
                    Text(
                        state.newVersionNotes.ifBlank { "নতুন সংস্করণে কিছু উন্নতি ও সংশোধন আছে।" },
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(
                        "ডাউনলোড শেষ হলে ফাইলটি খুলে ইনস্টল করুন। আগের সংস্করণের ওপরেই বসবে।",
                        style = MaterialTheme.typography.labelMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 12.dp),
                    )
                }
            },
            confirmButton = {
                Button(onClick = { showWhatsNew = false; openUrl(context, APK_URL) }) { Text("ডাউনলোড") }
            },
            dismissButton = {
                androidx.compose.material3.TextButton(onClick = { showWhatsNew = false }) { Text("পরে") }
            },
        )
    }

    if (showSearch) {
        BackHandler(enabled = viewing == null) { showSearch = false }
        LaunchedEffect(Unit) { vm.loadPast() }
        SearchScreen(
            current = feed?.stories ?: emptyList(),
            past = state.past,
            loading = state.pastLoading,
            onOpenStory = { viewing = it },
            onClose = { showSearch = false },
        )
    }
    viewing?.let { story ->
        BackHandler { viewing = null }
        Surface(color = MaterialTheme.colorScheme.background, modifier = Modifier.fillMaxSize()) {
            Box(Modifier.fillMaxSize()) {
                StoryPage(
                    s = story,
                    onOpen = { url -> openUrl(context, url) },
                    onShare = { sharing = story },
                    onArchive = { archiving = story },
                )
                Box(Modifier.statusBarsPadding().padding(horizontal = 14.dp, vertical = 8.dp)) {
                    RoundButton(Icons.AutoMirrored.Filled.ArrowBack, "ফিরে যান") { viewing = null }
                }
            }
        }
    }
    sharing?.let { story ->
        ShareCardDialog(
            s = story,
            onTextShare = { shareStory(context, story); sharing = null },
            onClose = { sharing = null },
        )
    }
    archiving?.let { story ->
        ArchiveDialog(s = story, onClose = { archiving = null })
    }

    if (showSettings) {
        BackHandler { showSettings = false }
        SettingsScreen(
            themeMode = state.themeMode,
            onTheme = vm::setTheme,
            accent = state.accent,
            onAccent = vm::setAccent,
            onFeedback = { message, contact, done -> vm.sendFeedback(message, contact, done) },
            onClose = { showSettings = false },
        )
    }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StoryPage(s: Story, onOpen: (String) -> Unit, onShare: () -> Unit, onArchive: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    BoxWithConstraints(Modifier.fillMaxSize()) {
        val imageHeight = maxHeight * 0.40f
        val overlap = 22.dp

        // photo (or a plain coloured panel when there is none)
        // the photo itself does not react to taps (a tap there was too easy to hit while swiping or reaching
        // for the menu button); the small photo-credit tag on it opens the source instead
        Box(
            Modifier
                .fillMaxWidth()
                .height(imageHeight),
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
                val credit = s.imageCredit ?: s.sources.firstOrNull()?.name?.let { "ছবি: $it" }
                val link = s.sources.firstOrNull()?.url
                if (s.imageUrl != null && !imageFailed && credit != null && link != null) {
                    // takes the free space and sits at its right end, next to the share button
                    Box(
                        Modifier.weight(1f).padding(start = 8.dp, end = 8.dp),
                        contentAlignment = Alignment.CenterEnd,
                    ) {
                        CreditTag(credit) { onOpen(link) }
                    }
                } else {
                    Spacer(Modifier.weight(1f))
                }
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
                    if (s.sources.isNotEmpty()) {
                        Surface(
                            color = Color.Transparent,
                            shape = RoundedCornerShape(50),
                            border = androidx.compose.foundation.BorderStroke(1.dp, colors.surfaceVariant),
                            modifier = Modifier
                                .clip(RoundedCornerShape(50))
                                .clickable(onClick = onArchive),
                        ) {
                            Text(
                                "আর্কাইভ",
                                style = type.labelMedium,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
                            )
                        }
                    }
                    Spacer(Modifier.weight(1f)) // the photo credit is shown on the photo itself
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
    sort: String,
    generatedAt: Long,
    onCategory: (String) -> Unit,
    onSort: (String) -> Unit,
    onSettings: () -> Unit,
    khelaCount: Int,
    onSearch: () -> Unit,
) {
    val type = MaterialTheme.typography
    val colors = MaterialTheme.colorScheme
    Column(
        Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding(),
    ) {
    Column(
        Modifier
            .weight(1f)
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 12.dp, vertical = 12.dp),
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 16.dp, end = 12.dp, top = 4.dp, bottom = 12.dp),
        ) {
            Text(
                text = buildAnnotatedString {
                    append("সার")
                    withStyle(SpanStyle(color = colors.primary)) { append("কথা") }
                },
                style = type.headlineSmall,
                fontWeight = FontWeight.Bold,
            )
            Spacer(Modifier.weight(1f))
            AppLogo(44)
        }
        NavigationDrawerItem(
            icon = { Icon(Icons.Filled.Search, contentDescription = null) },
            label = { Text("খবর খুঁজুন", fontSize = 16.sp) },
            selected = false,
            onClick = onSearch,
        )
        HorizontalDivider(Modifier.padding(vertical = 10.dp), color = colors.surfaceVariant)
        SectionTitle("সাজানো")
        MenuRow("সর্বশেষ খবর আগে", sort == SORT_LATEST, null) { onSort(SORT_LATEST) }
        MenuRow("গুরুত্বপূর্ণ খবর আগে", sort == SORT_TOP, null) { onSort(SORT_TOP) }
        MenuRow("পুরোনো খবর আগে", sort == SORT_OLDEST, null) { onSort(SORT_OLDEST) }
        HorizontalDivider(Modifier.padding(vertical = 10.dp), color = colors.surfaceVariant)
        SectionTitle("বিভাগ")
        MenuRow("সব খবর", selected == ALL, total) { onCategory(ALL) }
        categories.forEach { c ->
            MenuRow(c.name, c.id == selected, counts[c.id] ?: 0) { onCategory(c.id) }
        }
        KhelaMenuRow(selected == KHELA, khelaCount) { onCategory(KHELA) }
        if (generatedAt > 0L) {
            Text(
                "হালনাগাদ " + timeAgo(generatedAt) + " · সংস্করণ " + bnVersion(BuildConfig.VERSION_NAME),
                style = type.labelSmall,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(start = 16.dp, top = 16.dp),
            )
        }
    }
    // pinned at the bottom of the menu
    HorizontalDivider(color = colors.surfaceVariant)
    NavigationDrawerItem(
        icon = { Icon(Icons.Filled.Settings, contentDescription = null) },
        label = { Text("সেটিংস", fontSize = 16.sp) },
        selected = false,
        onClick = onSettings,
        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
    )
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

/** Dark tag on the photo with its credit; tapping it opens the source article. */
@Composable
private fun CreditTag(text: String, onClick: () -> Unit) {
    Surface(
        color = Color.Black.copy(alpha = 0.55f),
        shape = RoundedCornerShape(50),
        modifier = Modifier
            .clip(RoundedCornerShape(50))
            .clickable(onClick = onClick),
    ) {
        Text(
            "$text ↗",
            style = MaterialTheme.typography.labelMedium,
            color = Color.White,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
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


/** The app icon (a square in the chosen colour with the brief and সার / কথা), for use inside the app. */
@Composable
fun AppLogo(sizeDp: Int) {
    Box(
        Modifier
            .size(sizeDp.dp)
            .clip(RoundedCornerShape((sizeDp * 0.26f).dp))
            .background(LocalBrand.current),
        contentAlignment = Alignment.Center,
    ) {
        // the drawing is made for a 108-unit box of which the middle 72 is shown
        Image(
            painter = painterResource(R.drawable.ic_launcher_foreground),
            contentDescription = "সারকথা",
            modifier = Modifier.requiredSize((sizeDp * 1.5f).dp),
        )
    }
}

@Composable
private fun SettingsScreen(
    themeMode: Int,
    onTheme: (Int) -> Unit,
    accent: Int,
    onAccent: (Int) -> Unit,
    onFeedback: (message: String, contact: String, done: (Boolean) -> Unit) -> Unit,
    onClose: () -> Unit,
) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    var writing by rememberSaveable { mutableStateOf(false) }
    var customizing by rememberSaveable { mutableStateOf(false) }
    if (writing) {
        BackHandler { writing = false }
        FeedbackScreen(onSend = onFeedback, onClose = { writing = false })
        return
    }
    if (customizing) {
        BackHandler { customizing = false }
        CustomizeScreen(themeMode, onTheme, accent, onAccent, onClose = { customizing = false })
        return
    }
    Surface(color = colors.background, modifier = Modifier.fillMaxSize()) {
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .verticalScroll(rememberScrollState()),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(8.dp)) {
                Box(
                    Modifier
                        .size(48.dp)
                        .clip(CircleShape)
                        .clickable(onClick = onClose),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "ফিরে যান", tint = colors.onBackground)
                }
                Text("সেটিংস", style = type.titleLarge, fontWeight = FontWeight.Bold, color = colors.onBackground)
            }

            SettingsCard("কাস্টমাইজেশন") {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { customizing = true }
                        .padding(horizontal = 20.dp, vertical = 14.dp),
                ) {
                    Column(Modifier.weight(1f)) {
                        Text("থিম ও রং", style = type.bodyLarge, fontWeight = FontWeight.SemiBold, color = colors.onSurface)
                        val themeName = when (themeMode) {
                            THEME_LIGHT -> "লাইট"
                            THEME_DARK -> "ডার্ক"
                            else -> "ফোনের সেটিং অনুযায়ী"
                        }
                        Text(
                            "এখন: $themeName · ${accentOf(accent).name}",
                            style = type.bodyMedium,
                            color = colors.onSurfaceVariant,
                            modifier = Modifier.padding(top = 4.dp),
                        )
                    }
                    Box(
                        Modifier
                            .padding(start = 12.dp)
                            .size(22.dp)
                            .clip(CircleShape)
                            .background(accentOf(accent).brand),
                    )
                }
            }

            SettingsCard("মতামত") {
                Column(
                    Modifier
                        .fillMaxWidth()
                        .clickable { writing = true }
                        .padding(horizontal = 20.dp, vertical = 14.dp),
                ) {
                    Text("মতামত বা সমস্যা জানান", style = type.bodyLarge, fontWeight = FontWeight.SemiBold, color = colors.onSurface)
                    Text(
                        "কী ভালো লাগল, কী বদলানো দরকার, বা কোনো ভুল চোখে পড়লে লিখে পাঠান।",
                        style = type.bodyMedium,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.padding(top = 4.dp),
                    )
                }
            }

            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.padding(start = 24.dp, top = 24.dp, bottom = 24.dp),
            ) {
                AppLogo(32)
                Text(
                    "সারকথা · সংস্করণ " + bnVersion(BuildConfig.VERSION_NAME),
                    style = type.labelMedium,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.padding(start = 10.dp),
                )
            }
        }
    }
}

/** Customisation: theme (phone / light / dark) and the app colour. Opened from Settings. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun CustomizeScreen(
    themeMode: Int,
    onTheme: (Int) -> Unit,
    accent: Int,
    onAccent: (Int) -> Unit,
    onClose: () -> Unit,
) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    Surface(color = colors.background, modifier = Modifier.fillMaxSize()) {
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .verticalScroll(rememberScrollState()),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(8.dp)) {
                Box(
                    Modifier
                        .size(48.dp)
                        .clip(CircleShape)
                        .clickable(onClick = onClose),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "ফিরে যান", tint = colors.onBackground)
                }
                Text("কাস্টমাইজেশন", style = type.titleLarge, fontWeight = FontWeight.Bold, color = colors.onBackground)
            }

            SettingsCard("থিম") {
                listOf(
                    THEME_PHONE to "ফোনের সেটিং অনুযায়ী",
                    THEME_LIGHT to "লাইট (হালকা)",
                    THEME_DARK to "ডার্ক (গাঢ়)",
                ).forEach { (mode, label) ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onTheme(mode) }
                            .padding(horizontal = 8.dp, vertical = 4.dp),
                    ) {
                        RadioButton(selected = themeMode == mode, onClick = { onTheme(mode) })
                        Text(label, style = type.bodyLarge, color = colors.onSurface)
                    }
                }
            }

            SettingsCard("রং") {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                    modifier = Modifier.padding(start = 12.dp, end = 12.dp, top = 6.dp, bottom = 8.dp),
                ) {
                    ACCENTS.forEach { a ->
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            modifier = Modifier
                                .clip(RoundedCornerShape(12.dp))
                                .clickable { onAccent(a.id) }
                                .padding(horizontal = 10.dp, vertical = 6.dp),
                        ) {
                            Box(
                                Modifier
                                    .size(40.dp)
                                    .clip(CircleShape)
                                    .background(a.brand),
                                contentAlignment = Alignment.Center,
                            ) {
                                if (accent == a.id) {
                                    Icon(Icons.Filled.Check, contentDescription = "বেছে নেওয়া", tint = Color.White)
                                }
                            }
                            Text(
                                a.name,
                                style = type.labelMedium,
                                fontWeight = if (accent == a.id) FontWeight.Bold else FontWeight.Normal,
                                color = colors.onSurface,
                                modifier = Modifier.padding(top = 4.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SettingsCard(title: String, content: @Composable () -> Unit) {
    Text(
        title,
        style = MaterialTheme.typography.labelLarge,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        modifier = Modifier.padding(start = 24.dp, top = 16.dp, bottom = 6.dp),
    )
    Surface(
        color = MaterialTheme.colorScheme.surface,
        shape = RoundedCornerShape(16.dp),
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp),
    ) {
        Column(Modifier.padding(vertical = 6.dp)) { content() }
    }
}


/** Feedback box: the message goes straight to the owner's Google Form. No email or account needed. */
@Composable
private fun FeedbackScreen(
    onSend: (message: String, contact: String, done: (Boolean) -> Unit) -> Unit,
    onClose: () -> Unit,
) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    var message by rememberSaveable { mutableStateOf("") }
    var contact by rememberSaveable { mutableStateOf("") }
    var sending by remember { mutableStateOf(false) }
    var sent by rememberSaveable { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    Surface(color = colors.background, modifier = Modifier.fillMaxSize()) {
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding()
                .verticalScroll(rememberScrollState()),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(8.dp)) {
                Box(
                    Modifier
                        .size(48.dp)
                        .clip(CircleShape)
                        .clickable(onClick = onClose),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "ফিরে যান", tint = colors.onBackground)
                }
                Text("মতামত", style = type.titleLarge, fontWeight = FontWeight.Bold, color = colors.onBackground)
            }
            if (sent) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(32.dp),
                ) {
                    Text("ধন্যবাদ!", style = type.headlineSmall, fontWeight = FontWeight.Bold, color = colors.primary)
                    Text(
                        "আপনার মতামত পৌঁছেছে। সারকথাকে আরও ভালো করতে এটি কাজে লাগবে।",
                        style = type.bodyLarge,
                        color = colors.onBackground,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.padding(top = 10.dp),
                    )
                    Button(onClick = onClose, modifier = Modifier.padding(top = 20.dp)) { Text("ঠিক আছে") }
                }
                return@Column
            }
            Text(
                "কী ভালো লাগল, কী বদলানো দরকার, কোনো খবরে ভুল চোখে পড়ল কি না, লিখে পাঠান।",
                style = type.bodyMedium,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 24.dp, vertical = 4.dp),
            )
            OutlinedTextField(
                value = message,
                onValueChange = { message = it; failed = false },
                label = { Text("আপনার মতামত") },
                minLines = 5,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 8.dp),
            )
            OutlinedTextField(
                value = contact,
                onValueChange = { contact = it },
                label = { Text("যোগাযোগ (ঐচ্ছিক)") },
                placeholder = { Text("উত্তর চাইলে ফোন, ইমেইল বা ফেসবুক") },
                singleLine = true,
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 4.dp),
            )
            if (failed) {
                Text(
                    "পাঠানো যায়নি। ইন্টারনেট সংযোগ দেখে আবার চেষ্টা করুন। আপনার লেখা মুছে যায়নি।",
                    style = type.bodyMedium,
                    color = colors.error,
                    modifier = Modifier.padding(horizontal = 24.dp, vertical = 6.dp),
                )
            }
            Button(
                enabled = message.isNotBlank() && !sending,
                onClick = {
                    sending = true
                    failed = false
                    onSend(message, contact) { ok ->
                        sending = false
                        if (ok) sent = true else failed = true
                    }
                },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 12.dp),
            ) {
                if (sending) {
                    CircularProgressIndicator(
                        strokeWidth = 2.dp,
                        color = colors.onPrimary,
                        modifier = Modifier.size(18.dp),
                    )
                } else {
                    Text("পাঠান", fontSize = 16.sp)
                }
            }
            Text(
                "অ্যাপের সংস্করণ ও ফোনের মডেল সঙ্গে যাবে, যাতে সমস্যা খুঁজে পাওয়া সহজ হয়।",
                style = type.labelSmall,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(horizontal = 24.dp),
            )
        }
    }
}

// ------------------------------------------------------------ আজকের খেলা (today's matches on TV), added in 0.0.5

private val BN_MONTHS = listOf(
    "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ", "এপ্রিল", "মে", "জুন", "জুলাই", "আগস্ট", "সেপ্টেম্বর", "অক্টোবর", "নভেম্বর", "ডিসেম্বর",
)

/** "2026-12-19" -> "১৯ ডিসেম্বর" */
private fun bnDate(isoDate: String): String {
    val parts = isoDate.split("-")
    val month = parts.getOrNull(1)?.toIntOrNull() ?: return ""
    val day = parts.getOrNull(2)?.toIntOrNull() ?: return ""
    return bn(day) + " " + (BN_MONTHS.getOrNull(month - 1) ?: "")
}

/** The menu item: smaller than the categories, in its own orange colour. */
@Composable
private fun KhelaMenuRow(selected: Boolean, count: Int, onClick: () -> Unit) {
    val dark = MaterialTheme.colorScheme.background.luminance() < 0.5f
    val orange = khelaColor(dark)
    Surface(
        color = if (selected) orange else khelaSoft(dark),
        shape = RoundedCornerShape(50),
        border = androidx.compose.foundation.BorderStroke(1.dp, orange),
        modifier = Modifier
            .padding(start = 12.dp, top = 4.dp, bottom = 6.dp)
            .clip(RoundedCornerShape(50))
            .clickable(onClick = onClick),
    ) {
        Text(
            if (count > 0) "আজকের খেলা · " + bn(count) else "আজকের খেলা",
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.SemiBold,
            color = if (selected) Color.White else orange,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 6.dp),
        )
    }
}

/** The schedule: one card, grouped by sport, scrollable however many matches there are. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun KhelaScreen(k: AjkerKhela?, onOpen: (String) -> Unit) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    val dark = colors.background.luminance() < 0.5f
    val orange = khelaColor(dark)
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(start = 14.dp, end = 14.dp, top = 64.dp, bottom = 24.dp),
    ) {
        Surface(
            color = colors.surface,
            shape = RoundedCornerShape(16.dp),
            border = androidx.compose.foundation.BorderStroke(1.dp, orange),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        "টিভিতে আজকের খেলা",
                        style = type.titleLarge,
                        fontWeight = FontWeight.Bold,
                        color = orange,
                        modifier = Modifier.weight(1f),
                    )
                    if (k != null && k.date.isNotBlank()) {
                        Text(bnDate(k.date), style = type.labelLarge, color = colors.onSurfaceVariant)
                    }
                }
                val items = k?.items ?: emptyList()
                if (items.isEmpty()) {
                    Text(
                        "আজকের খেলার তালিকা এখনো আসেনি। সাধারণত সকাল ৭–৯টার মধ্যে আসে।",
                        style = type.bodyLarge,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.padding(top = 12.dp, bottom = 4.dp),
                    )
                } else {
                    // one group per sport, in the order sports first appear; times stay in the list's order
                    items.groupBy { it.sport }.forEach { (sport, rows) ->
                        Text(
                            sport,
                            style = type.labelLarge,
                            fontWeight = FontWeight.Bold,
                            color = orange,
                            modifier = Modifier.padding(top = 14.dp, bottom = 4.dp),
                        )
                        rows.forEach { m ->
                            HorizontalDivider(color = colors.surfaceVariant)
                            Row(Modifier.padding(vertical = 8.dp)) {
                                Text(
                                    m.time,
                                    style = type.labelLarge,
                                    fontWeight = FontWeight.SemiBold,
                                    color = colors.onSurface,
                                    modifier = Modifier.width(96.dp),
                                )
                                Column(Modifier.weight(1f)) {
                                    Text(m.match, style = type.bodyLarge, fontWeight = FontWeight.SemiBold, color = colors.onSurface)
                                    val detail = listOf(m.tournament, m.channels).filter { d -> d.isNotBlank() }.joinToString(" · ")
                                    if (detail.isNotBlank()) {
                                        Text(detail, style = type.bodyMedium, color = colors.onSurfaceVariant)
                                    }
                                }
                            }
                        }
                    }
                }
                if (k != null && k.sources.isNotEmpty()) {
                    HorizontalDivider(Modifier.padding(top = 10.dp, bottom = 4.dp), color = colors.surfaceVariant)
                    FlowRow(verticalArrangement = Arrangement.Center) {
                        val head = (if (k.updatedAt > 0L) "হালনাগাদ " + timeAgo(k.updatedAt) + " · " else "") + "সূত্র:"
                        Text(head, style = type.labelMedium, color = colors.onSurfaceVariant, modifier = Modifier.padding(vertical = 6.dp))
                        k.sources.forEach { src ->
                            Text(
                                src.name + " ↗",
                                style = type.labelMedium,
                                fontWeight = FontWeight.SemiBold,
                                color = colors.primary,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(6.dp))
                                    .clickable { onOpen(src.url) }
                                    .padding(horizontal = 6.dp, vertical = 6.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

// ------------------------------------------------------------ search, added in 0.0.5

/** Every word of the query must appear in the headline or the brief (Bangla or English, any letter case). */
private fun matches(s: Story, words: List<String>): Boolean {
    val text = (s.headline + " " + s.summary).lowercase()
    return words.all { text.contains(it) }
}

@Composable
private fun SearchScreen(
    current: List<Story>,
    past: List<Story>?,
    loading: Boolean,
    onOpenStory: (Story) -> Unit,
    onClose: () -> Unit,
) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    var query by rememberSaveable { mutableStateOf("") }
    val words = remember(query) { query.lowercase().split(" ").map { it.trim() }.filter { it.isNotEmpty() } }
    val results = remember(words, current, past) {
        if (words.isEmpty()) {
            emptyList()
        } else {
            val seen = HashSet<String>()
            (current + (past ?: emptyList()))
                .filter { seen.add(it.id) && matches(it, words) }
                .sortedByDescending { if (it.publishedAt > 0L) it.publishedAt else it.updatedAt }
                .take(100)
        }
    }
    Surface(color = colors.background, modifier = Modifier.fillMaxSize()) {
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding(),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(8.dp)) {
                Box(
                    Modifier
                        .size(48.dp)
                        .clip(CircleShape)
                        .clickable(onClick = onClose),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "ফিরে যান", tint = colors.onBackground)
                }
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    placeholder = { Text("খবর খুঁজুন: নাম, জায়গা, বিষয়…") },
                    singleLine = true,
                    trailingIcon = {
                        if (query.isNotEmpty()) {
                            Box(
                                Modifier
                                    .size(40.dp)
                                    .clip(CircleShape)
                                    .clickable { query = "" },
                                contentAlignment = Alignment.Center,
                            ) {
                                Icon(Icons.Filled.Close, contentDescription = "মুছুন")
                            }
                        }
                    },
                    modifier = Modifier
                        .weight(1f)
                        .padding(end = 8.dp),
                )
            }
            val note = when {
                loading -> "গত ৭ দিনের খবর আনা হচ্ছে… এখন শুধু এখনকার খবরে খোঁজা হচ্ছে।"
                past == null || past.isEmpty() -> "এখনকার খবরে খোঁজা হচ্ছে (পুরোনো খবর আনা যায়নি)।"
                else -> "এখনকার ও গত ৭ দিনের " + bn(past.size) + "টি খবরে খোঁজা হচ্ছে।"
            }
            Text(note, style = type.labelMedium, color = colors.onSurfaceVariant, modifier = Modifier.padding(horizontal = 20.dp))
            Column(
                Modifier
                    .fillMaxSize()
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 14.dp, vertical = 8.dp),
            ) {
                if (words.isNotEmpty() && results.isEmpty()) {
                    Text(
                        "কিছু পাওয়া যায়নি। অন্য শব্দে চেষ্টা করুন।",
                        style = type.bodyLarge,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.padding(16.dp),
                    )
                }
                if (results.size == 100) {
                    Text(
                        "প্রথম ১০০টি ফল দেখানো হচ্ছে। আরও শব্দ যোগ করে খোঁজ ছোট করুন।",
                        style = type.labelMedium,
                        color = colors.onSurfaceVariant,
                        modifier = Modifier.padding(horizontal = 6.dp, vertical = 4.dp),
                    )
                }
                results.forEach { s ->
                    Surface(
                        color = colors.surface,
                        shape = RoundedCornerShape(14.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 5.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .clickable { onOpenStory(s) },
                    ) {
                        Column(Modifier.padding(horizontal = 14.dp, vertical = 12.dp)) {
                            Text(
                                s.categoryName + " · " + timeAgo(if (s.publishedAt > 0L) s.publishedAt else s.updatedAt),
                                style = type.labelMedium,
                                color = colors.primary,
                            )
                            Text(
                                s.headline,
                                style = type.titleMedium,
                                fontWeight = FontWeight.Bold,
                                color = colors.onSurface,
                                modifier = Modifier.padding(top = 4.dp),
                            )
                            Text(
                                s.summary,
                                style = type.bodyMedium,
                                color = colors.onSurfaceVariant,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.padding(top = 4.dp),
                            )
                        }
                    }
                }
            }
        }
    }
}

// ------------------------------------------------------------ archive (Internet Archive), added in 0.0.5
// A permanent copy of a source article on web.archive.org, for people who cite news: if an outlet later edits or
// deletes the article, the archived copy still shows what it said. Only the Internet Archive's own pages open.

/** Bangla letters in a link written as codes, as the Internet Archive's addresses need. */
private fun asciiUrl(url: String): String = buildString {
    url.forEach { c -> if (c.code < 128) append(c) else append(java.net.URLEncoder.encode(c.toString(), "UTF-8")) }
}

@Composable
private fun ArchiveDialog(s: Story, onClose: () -> Unit) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val prefs = remember { context.getSharedPreferences("archived", Context.MODE_PRIVATE) }
    var chosen by remember { mutableStateOf(if (s.sources.size == 1) s.sources.first() else null) }
    var note by remember { mutableStateOf("") }
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    AlertDialog(
        onDismissRequest = onClose,
        title = {
            Text(chosen?.name ?: "কোন খবরটা আর্কাইভ করবেন?", fontWeight = FontWeight.Bold)
        },
        text = {
            Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                val src = chosen
                if (src == null) {
                    Text("Internet Archive-এ খবরের স্থায়ী কপি", style = type.bodyMedium, color = colors.onSurfaceVariant)
                    s.sources.forEach { x ->
                        Column(
                            Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(10.dp))
                                .clickable { chosen = x; note = "" }
                                .padding(vertical = 10.dp, horizontal = 4.dp),
                        ) {
                            Text(x.name, style = type.bodyLarge, fontWeight = FontWeight.SemiBold)
                            val sub = if (prefs.contains(x.url)) "এই ফোন থেকে আর্কাইভে পাঠানো হয়েছে ✓" else x.title
                            if (sub.isNotBlank()) {
                                Text(
                                    sub,
                                    style = type.bodyMedium,
                                    color = if (prefs.contains(x.url)) colors.primary else colors.onSurfaceVariant,
                                    maxLines = 2,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                } else {
                    ArchiveOption("এখনই স্থায়ী কপি সেভ করুন", "পরে খবর বদলালেও এই কপি থাকবে", true) {
                        openUrl(context, "https://web.archive.org/save/" + asciiUrl(src.url))
                        prefs.edit().putLong(src.url, System.currentTimeMillis()).apply()
                        note = "Internet Archive খুলেছে। সেভ শেষ হলে সেখানে ঠিকানার ঘরে স্থায়ী লিংক পাবেন।"
                    }
                    ArchiveOption("আগে সেভ করা কপি দেখুন", "খবর বদলানোর আগের রূপ দেখতে কাজে লাগে", false) {
                        openUrl(context, "https://web.archive.org/web/*/" + asciiUrl(src.url))
                    }
                    ArchiveOption("মূল লিংক কপি করুন", "", false) {
                        clipboard.setText(AnnotatedString(src.url))
                        note = "লিংক কপি হয়েছে।"
                    }
                    if (note.isNotBlank()) {
                        Text(note, style = type.bodyMedium, color = colors.primary, modifier = Modifier.padding(top = 8.dp))
                    }
                }
            }
        },
        confirmButton = {
            androidx.compose.material3.TextButton(onClick = onClose) { Text("বন্ধ করুন") }
        },
        dismissButton = if (chosen != null && s.sources.size > 1) {
            { androidx.compose.material3.TextButton(onClick = { chosen = null; note = "" }) { Text("পেছনে") } }
        } else {
            null
        },
    )
}

@Composable
private fun ArchiveOption(title: String, sub: String, strong: Boolean, onClick: () -> Unit) {
    val colors = MaterialTheme.colorScheme
    val type = MaterialTheme.typography
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .clickable(onClick = onClick)
            .padding(vertical = 10.dp, horizontal = 4.dp),
    ) {
        Text(
            title,
            style = type.bodyLarge,
            fontWeight = FontWeight.SemiBold,
            color = if (strong) colors.primary else colors.onSurface,
        )
        if (sub.isNotBlank()) Text(sub, style = type.bodyMedium, color = colors.onSurfaceVariant)
    }
}
