package com.munim.sarkotha

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay

/** The "১৫ / ৬০০" counter on the photo: tapping it asks for a news number. */
@Composable
fun CounterPill(text: String, onClick: () -> Unit) {
    // as tall as the round buttons beside it, so it is easy to hit; the white label inside looks as before
    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier
            .height(42.dp)
            .clip(RoundedCornerShape(50))
            .clickable(onClickLabel = "নম্বর দিয়ে খবরে যান", onClick = onClick),
    ) {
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
}

/** Asks for a news number and goes there. `current` and `count` are for the list on screen (its category and order). */
@Composable
fun JumpDialog(current: Int, count: Int, onGo: (page: Int) -> Unit, onClose: () -> Unit) {
    var digits by rememberSaveable { mutableStateOf("") }
    var wrong by rememberSaveable { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) {
        delay(100) // the window must be on screen before the keyboard can open
        try {
            focus.requestFocus()
        } catch (e: IllegalStateException) {
        }
    }
    fun go() {
        val page = pageOfNumber(digits, count)
        if (page == null) wrong = true else onGo(page)
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("কত নম্বর খবরে যাবেন?", fontWeight = FontWeight.Bold) },
        text = {
            OutlinedTextField(
                value = digits,
                onValueChange = {
                    digits = typedDigits(it)
                    wrong = false
                },
                singleLine = true,
                isError = wrong,
                textStyle = MaterialTheme.typography.titleLarge,
                // typed as 92 or ৯২, always shown as ৯২
                visualTransformation = { typed ->
                    TransformedText(AnnotatedString(bnVersion(typed.text)), OffsetMapping.Identity)
                },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Go),
                keyboardActions = KeyboardActions(onGo = { go() }),
                supportingText = {
                    Text(
                        if (wrong) {
                            "১ থেকে " + bn(count) + "-এর মধ্যে একটি নম্বর লিখুন"
                        } else {
                            "১ থেকে " + bn(count) + " · এখন আছেন " + bn(current) + " নম্বরে"
                        },
                    )
                },
                modifier = Modifier.fillMaxWidth().focusRequester(focus),
            )
        },
        confirmButton = { Button(onClick = { go() }) { Text("যান") } },
        dismissButton = { TextButton(onClick = onClose) { Text("বাতিল") } },
    )
}

/** An earthquake in or near Bangladesh in the last hours. Its colour is fixed, whatever app colour is chosen. */
@Composable
fun QuakeBanner(q: Quake, stronger: Quake?, now: Long, onOpen: () -> Unit, onClose: () -> Unit) {
    Surface(
        color = Color(0xFF7A2E0E),
        contentColor = Color.White,
        shape = RoundedCornerShape(12.dp),
        shadowElevation = 2.dp,
        modifier = Modifier
            .fillMaxWidth()
            .padding(top = 8.dp)
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onOpen),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f).padding(start = 14.dp, top = 10.dp, bottom = 10.dp)) {
                Text(quakeTitle(q), style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
                Text(quakeDetails(q, now), style = MaterialTheme.typography.bodyMedium)
                if (stronger != null) {
                    Text(
                        "এর আগে আরও বড়: " + quakeDetails(stronger, now),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
                Text("সূত্র: ইউএসজিএস, প্রাথমিক হিসাব", style = MaterialTheme.typography.labelSmall)
            }
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier.size(48.dp).clip(CircleShape).clickable(onClick = onClose),
            ) {
                Icon(Icons.Filled.Close, contentDescription = "বন্ধ করুন", modifier = Modifier.size(20.dp))
            }
        }
    }
}
