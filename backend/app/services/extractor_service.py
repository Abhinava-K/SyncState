import asyncio
import io
import json
import uuid
import re
import base64
from typing import List, Dict, Any, Tuple, Optional
import httpx
from app.config import settings
from app.schemas.payloads import (
    DiarizedTurn,
    ExtractedDecision,
    ExtractedActionItem,
    ActionLifecycleUpdate,
    DecisionStatus,
    OpenDecision,
    MeetingBrief,
    ConflictRecord,
)

class ExtractorService:
    def __init__(self):
        pass

    @property
    def api_key(self):
        return settings.GEMINI_API_KEY

    def parse_vtt(self, content: str) -> List[DiarizedTurn]:
        """
        Parses standard WebVTT exported from Zoom, Meet, Teams, or Otter.
        Handles both voice tags `<v Speaker>Text</v>` and `Speaker: Text`.
        """
        turns: List[DiarizedTurn] = []
        content = content.replace('\r\n', '\n').replace('\r', '\n')
        blocks = re.split(r'\n\s*\n', content.strip())
        turn_idx = 0

        for block in blocks:
            lines = [l.strip() for l in block.split('\n') if l.strip()]
            lines = [l for l in lines if not l.startswith('WEBVTT') and not l.startswith('NOTE')]
            if not lines:
                continue

            time_line_idx = -1
            timestamp = f"0{turn_idx}:00"
            for i, line in enumerate(lines):
                if '-->' in line:
                    time_line_idx = i
                    m_time = re.search(r'(\d{2}:\d{2}(?::\d{2})?)', line)
                    if m_time:
                        timestamp = m_time.group(1)
                    break

            if time_line_idx != -1 and time_line_idx + 1 < len(lines):
                text_content = " ".join(lines[time_line_idx + 1:])
                # Check <v Speaker>Text</v>
                v_match = re.search(r'<v\s+([^>]+)>(.*?)(?:</v>)?$', text_content)
                if v_match:
                    speaker = v_match.group(1).strip()
                    clean_text = v_match.group(2).strip()
                else:
                    # Check Speaker: Text
                    s_match = re.match(r'^([A-Za-z0-9\s\(\)]+?)\s*:\s*(.+)$', text_content)
                    if s_match:
                        speaker = s_match.group(1).strip()
                        clean_text = s_match.group(2).strip()
                    else:
                        speaker = f"Speaker {turn_idx + 1}"
                        clean_text = text_content

                if clean_text:
                    turns.append(DiarizedTurn(
                        turn_index=turn_idx,
                        speaker=speaker,
                        timestamp=timestamp,
                        text=clean_text
                    ))
                    turn_idx += 1

        return turns

    def parse_srt(self, content: str) -> List[DiarizedTurn]:
        """
        Parses standard SubRip (.srt) subtitle files.
        """
        turns: List[DiarizedTurn] = []
        blocks = re.split(r'\n\s*\n', content.strip())
        turn_idx = 0

        for block in blocks:
            lines = [l.strip() for l in block.split('\n') if l.strip()]
            if len(lines) >= 3 and lines[0].isdigit() and '-->' in lines[1]:
                timestamp_line = lines[1]
                m_time = re.search(r'(\d{2}:\d{2}(?::\d{2})?)', timestamp_line)
                timestamp = m_time.group(1) if m_time else f"0{turn_idx}:00"
                text_content = " ".join(lines[2:])

                s_match = re.match(r'^([A-Za-z0-9\s\(\)]+?)\s*:\s*(.+)$', text_content)
                if s_match:
                    speaker = s_match.group(1).strip()
                    clean_text = s_match.group(2).strip()
                else:
                    speaker = f"Speaker {turn_idx + 1}"
                    clean_text = text_content

                turns.append(DiarizedTurn(
                    turn_index=turn_idx,
                    speaker=speaker,
                    timestamp=timestamp,
                    text=clean_text
                ))
                turn_idx += 1

        return turns

    def parse_raw_text(self, text: str) -> List[DiarizedTurn]:
        """
        Auto-detects format (VTT, SRT, or dialogue transcript) and parses accordingly.
        """
        text_strip = text.strip()
        if text_strip.startswith('WEBVTT'):
            return self.parse_vtt(text)
        if re.match(r'^\d+\s*\n\d{2}:\d{2}', text_strip):
            return self.parse_srt(text)

        lines = [line.strip() for line in text.strip().split("\n") if line.strip()]
        turns: List[DiarizedTurn] = []
        turn_idx = 0

        for line in lines:
            # Pattern 1: Rahul (02:15): text
            m1 = re.match(r'^([A-Za-z0-9\s\(\)]+?)\s*\(([\d:]+)\)\s*:\s*(.+)$', line)
            if m1:
                turns.append(DiarizedTurn(
                    turn_index=turn_idx,
                    speaker=m1.group(1).strip(),
                    timestamp=m1.group(2).strip(),
                    text=m1.group(3).strip()
                ))
                turn_idx += 1
                continue

            # Pattern 2: [02:15] Rahul: text
            m2 = re.match(r'^\[([\d:]+)\]\s*([A-Za-z0-9\s\(\)]+?)\s*:\s*(.+)$', line)
            if m2:
                turns.append(DiarizedTurn(
                    turn_index=turn_idx,
                    speaker=m2.group(2).strip(),
                    timestamp=m2.group(1).strip(),
                    text=m2.group(3).strip()
                ))
                turn_idx += 1
                continue

            # Pattern 3: Rahul: text or Sam (Engineering Manager): text
            m3 = re.match(r'^([A-Za-z0-9\s\(\)]+?)\s*:\s*(.+)$', line)
            if m3:
                turns.append(DiarizedTurn(
                    turn_index=turn_idx,
                    speaker=m3.group(1).strip(),
                    timestamp=f"0{turn_idx}:15",
                    text=m3.group(2).strip()
                ))
                turn_idx += 1
                continue

            # Generic fallback if no speaker marker
            turns.append(DiarizedTurn(
                turn_index=turn_idx,
                speaker=f"Speaker",
                timestamp=f"0{turn_idx}:00",
                text=line
            ))
            turn_idx += 1

        return turns

    def transcribe_audio_bytes(self, audio_bytes: bytes) -> List[DiarizedTurn]:
        """
        Transcribes audio bytes using Python SpeechRecognition engine over standard HTTPS REST.
        Handles standard PCM WAV without requiring browser WebSockets.
        """
        import speech_recognition as sr
        import io

        r = sr.Recognizer()
        buf = io.BytesIO(audio_bytes)
        
        try:
            with sr.AudioFile(buf) as source:
                audio_data = r.record(source)
            text = r.recognize_google(audio_data)
        except sr.UnknownValueError:
            raise ValueError("No distinct speech detected in audio recording.")
        except Exception as e:
            raise ValueError(f"Audio transcription engine error: {str(e)}")

        return self.parse_raw_text(text)

    async def transcribe_speaker_chunks(self, speaker_chunks: List[Dict[str, Any]]) -> List[DiarizedTurn]:
        """
        Transcribe per-speaker acoustic WAV chunks in parallel using SpeechRecognition.
        Because each chunk is 1-18 seconds, avoids single-request STT truncation on long recordings
        and preserves exact timestamps and speaker attributions across the full meeting.
        """
        if not speaker_chunks:
            return []

        import speech_recognition as sr

        sem = asyncio.Semaphore(4)

        def _recognize_one(chunk_wav: bytes) -> str:
            r = sr.Recognizer()
            buf = io.BytesIO(chunk_wav)
            try:
                with sr.AudioFile(buf) as source:
                    audio_data = r.record(source)
                return r.recognize_google(audio_data).strip()
            except Exception:
                return ""

        async def _worker(idx: int, chunk: Dict[str, Any]) -> Tuple[int, Dict[str, Any], str]:
            async with sem:
                text = await asyncio.to_thread(_recognize_one, chunk["wav_bytes"])
                return idx, chunk, text

        results = await asyncio.gather(*(_worker(i, ch) for i, ch in enumerate(speaker_chunks)))
        turns: List[DiarizedTurn] = []
        for _idx, chunk, text in sorted(results, key=lambda x: x[0]):
            if not text:
                continue
            start_sec = float(chunk.get("start_sec") or 0.0)
            mins = int(start_sec // 60)
            secs = int(start_sec % 60)
            ts = f"{mins:02d}:{secs:02d}"
            speaker = chunk.get("speaker") or "Speaker 1"

            # Coalesce consecutive turns from the same speaker if gap is tiny
            if (
                turns
                and turns[-1].speaker == speaker
                and (len(turns[-1].text) + len(text)) < 360
            ):
                turns[-1].text = f"{turns[-1].text} {text}".strip()
            else:
                turns.append(DiarizedTurn(
                    turn_index=len(turns),
                    speaker=speaker,
                    timestamp=ts,
                    text=text[0].upper() + text[1:] if len(text) > 1 else text.upper(),
                ))

        return turns

    async def transcribe_audio_with_gemini(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/wav",
        speaker_hints: Optional[List[Dict[str, Any]]] = None,
        api_key_override: Optional[str] = None,
    ) -> List[DiarizedTurn]:
        """
        Transcribes raw audio recording directly using Gemini Multimodal Audio API.
        Performs automatic speaker diarization and timestamping, optionally guided
        by acoustic voiceprint segment hints.
        """
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if not effective_key:
            raise ValueError("GEMINI_API_KEY is required for real-time audio transcription.")

        b64_audio = base64.b64encode(audio_bytes).decode('utf-8')
        enrolled_hints = [h for h in (speaker_hints or []) if h.get("matched_profile")]
        hint_block = ""
        if enrolled_hints:
            def _fmt_ts(sec: float) -> str:
                m = int(sec // 60)
                s = int(sec % 60)
                return f"{m:02d}:{s:02d}"
            lines = [
                f"- {_fmt_ts(h['start_sec'])} to {_fmt_ts(h['end_sec'])}: {h['matched_profile']}"
                for h in enrolled_hints[:60]
            ]
            hint_block = (
                "\nVerified workspace voiceprint matches for specific time windows:\n"
                + "\n".join(lines)
                + "\nUse those exact enrolled speaker names for those matching voices across the recording.\n"
            )

        prompt = f"""
You are an expert audio transcription and speaker diarization system.
Listen closely to the voices in this recording and transcribe every spoken turn with accurate MM:SS timestamps.

Rules:
1. ALWAYS start a NEW line whenever a different voice begins speaking—even for short replies like "Fine.", "Well...", "Sure.", or "I don't think so.". Never combine two different speakers into one line.
2. Listen to each speaker's vocal tone and keep their label 100% consistent across the entire recording (e.g., Speaker 1, Speaker 2, Speaker 3, Speaker 4). Use Speaker 1, Speaker 2, etc. for voices unless matched to a verified workspace voiceprint below.
{hint_block}
Format your output strictly as one turn per line:
Speaker Name (MM:SS): Utterance

Example:
Speaker 1 (00:47): And then we can take a look at the products we're offering. So Maya, over to you.
Speaker 2 (00:53): Thanks, Marcus. Well, I've prepared some handouts.
"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent?key={effective_key}"
        payload = {
            "contents": [{
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": mime_type, "data": b64_audio}}
                ]
            }]
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                data = res.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                return self.parse_raw_text(raw_text)
            else:
                raise Exception(f"Gemini Audio Transcription API returned status {res.status_code}: {res.text}")

    async def extract_items(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str,
        allow_llm: bool = True,
        api_key_override: Optional[str] = None,
    ) -> Tuple[List[ExtractedDecision], List[ExtractedActionItem], List[ActionLifecycleUpdate]]:
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if allow_llm and effective_key:
            try:
                decisions, actions, updates = await self._call_gemini_extractor(
                    turns,
                    meeting_id,
                    api_key_override=effective_key,
                )
                if decisions or actions or updates:
                    return decisions, actions, updates
            except Exception:
                pass # Fall back to rule-based parser on any exception

        return self._heuristic_extractor(turns, meeting_id)

    def _heuristic_extractor(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str
    ) -> Tuple[List[ExtractedDecision], List[ExtractedActionItem], List[ActionLifecycleUpdate]]:
        decisions: List[ExtractedDecision] = []
        action_items: List[ExtractedActionItem] = []
        action_updates: List[ActionLifecycleUpdate] = []

        completion_pattern = r'\b(?:100%\s+complete|is\s+officially\s+complete|officially\s+complete|is\s+complete|are\s+complete|officially\s+deployed|deployed\s+to\s+staging\s+and\s+complete|completed\s+and\s+audited|merged\s+into\s+main|complete\s+with\s+\d+%\s+coverage|is\s+done|verified\s+in\s+sandbox|signed\s+off)\b'
        handoff_pattern = r'\b(?:taking\s+over(?:\s+complete)?\s+ownership\s+of|taking\s+over\s+ownership|hand(?:ing)?\s+off\s+(.+?)\s+to\s+([A-Za-z0-9_-]+)|taking\s+complete\s+ownership\s+of)\b'
        modification_pattern = r'\b(?:modified\s+the\s+scope|redefined\s+schema|updated\s+the\s+scope|scope\s+expanded|changed\s+requirements|modified\s+to\s+support)\b'

        decision_patterns = [
            (r'\b(?:we chose|we decided|let\'s agree|agreed on|we are adopting|we will use|will use|decision is|standardize on|consensus is|agreed to|we will(?:\s+have\s+to)?\s+start|we need to(?:\s+understand|\s+review|\s+hire|\s+address)?|hiring an external|we should put up|let\'s try|might be good if we|we should probably|let\'s go with)\b\s*(.+)', "Operations & Strategy"),
            (r'\b(?:migrate to|drop|switch to|stick with|sticking with|introduce\s+\w+\s+as)\b\s*(.+)', "Database Architecture"),
            (r'\b(?:(?:hard\s+)?release freeze|freeze deadline|target release freeze|deadline is set for|launch date is|descope\s+.+?\bto protect\b)\b\s*(.+)', "Release Timeline"),
            (r'\b(?:policy|pricing is|no longer allow|team policy|cost[- ]saving measures|budget this year)\b\s*(.+)', "Company Policy")
        ]

        question_pattern = r'(?:\?\s*$|^\s*(?:wait,\s*)?(?:what about|can we|could we|should we|how about|is it possible|did anyone|who has|are we|is there)\b)'

        manager_directive_patterns = [
            # "Rahul, please build..." or "David could you look for..."
            r'^(?:alright\s+|okay\s+|hey\s+)?([A-Za-z0-9_-]+)[,:\s]+(?:please|can you|could you|i need you to|i want you to|you will(?:\s+also)?|you\'ll(?:\s+also)?|you are handling|take lead on|take ownership of)\s+(.+)',
            # "Assigning to David: ..." or "Action item for Sarah: ..."
            r'\b(?:assigning\s+to|action\s+item\s+for|task\s+for)\s+([A-Za-z0-9_-]+)[:,\s]+(.+)',
            # "Assigning the payment gateway to Rahul by Friday"
            r'\b(?:assigning|assign)\s+(?:the\s+)?(.+?)\s+to\s+([A-Za-z0-9_-]+)\b(?:\s+(?:by|on|before|until)\s+.+)?',
            # "Rahul will handle / build / deliver..." or "QA will run..."
            r'^([A-Za-z0-9_-]+)\s+will\s+(?:also\s+)?(?:handle|build|deliver|lead|take ownership of|run|deploy|write|review|prepare)\s+(.+)'
        ]

        action_patterns = [
            r'\b(?:i will(?:\s+also)?|i\'ll(?:\s+also)?|i can(?:\s+also)?|will handle|taking ownership of|i am taking ownership of|i am building|i\'ll finish|assigned to|i can help out with|i\'ll look for|i can talk to|i\'ll reach out to|i will follow up on|i\'ll take care of)\b\s*(.+)',
            r'\b(?:please finish|can you finish|take lead on|action item:|suggest we review)\b\s*(.+)'
        ]

        action_lead_regex = r'^(?:.*?\b(?:i will(?:\s+also)?|i\'ll(?:\s+also)?|i can(?:\s+also)?|will handle|taking ownership of|i am taking ownership of|i am building|i\'ll finish|assigned to|i can help out with|i\'ll look for|i can talk to|i\'ll reach out to|i will follow up on|i\'ll take care of|let\'s have|please|can you|could you|i need you to|i want you to|you will(?:\s+also)?|you\'ll(?:\s+also)?|suggest we)\b\s*)'
        deadline_pattern = r'\b(?:by|before|until|due(?:\s+on)?|scheduled\s+for|on)\s+((?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|tonight|eod|end\s+of\s+day|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}(?:st|nd|rd|th)?|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|next\s+week))\b'
        work_action_regex = r'\b(?:build\w*|deliver\w*|implement\w*|develop\w*|create\w*|migrat\w*|integrat\w*|test\w*|deploy\w*|benchmark\w*|refactor\w*|design\w*|configure\w*|setup|write\w*|add\w*|own\w*|taking\s+ownership|take\s+ownership|run\w*|push\s+back|review\w*|look\s+for|hire\w*|hiring|prepar\w*|compar\w*|audit\w*|finish\w*)\b'

        for turn in turns:
            text = turn.text
            speaker = turn.speaker
            speaker_name = speaker.split("(")[0].strip()

            # 1. Check for Action Lifecycle Updates FIRST (Completions, Handoffs, Modifications)
            # This prevents task completions (e.g. "auth migration is complete") from being treated as decisions!
            is_lifecycle_update = False

            if re.search(completion_pattern, text, re.IGNORECASE):
                # Clean task title
                clean_title = text
                m_sub = re.sub(completion_pattern, '', clean_title, flags=re.IGNORECASE).strip()
                m_sub = re.sub(r'^(?:the\s+)?', '', m_sub, flags=re.IGNORECASE).strip()
                if len(m_sub) > 6:
                    clean_title = m_sub.rstrip(".,; ")
                    clean_title = clean_title[0].upper() + clean_title[1:]

                action_updates.append(ActionLifecycleUpdate(
                    id=f"upd_{uuid.uuid4().hex[:8]}",
                    task=clean_title,
                    update_type="COMPLETED",
                    speaker=speaker,
                    assignee=speaker_name,
                    details=f"Task completed and reported by {speaker_name}.",
                    turn_index=turn.turn_index,
                    verbatim_quote=text
                ))
                is_lifecycle_update = True

            elif re.search(handoff_pattern, text, re.IGNORECASE):
                m_ho = re.search(r'taking\s+over(?:\s+complete)?\s+ownership\s+of\s+(.+?)(?:\s+to|\s+by|\.|$)', text, re.IGNORECASE)
                m_handoff2 = re.search(r'hand(?:ing)?\s+off\s+(.+?)\s+to\s+([A-Za-z0-9_-]+)', text, re.IGNORECASE)
                
                new_assignee = speaker_name
                prev_assignee = "Previous Assignee"
                task_name = "Deliverable Ownership"

                if m_handoff2:
                    task_name = m_handoff2.group(1).strip()
                    new_assignee = m_handoff2.group(2).strip()
                    prev_assignee = speaker_name
                elif m_ho:
                    task_name = m_ho.group(1).strip()
                    # e.g., "Rahul, I am taking over..."
                    m_lead = re.match(r'^([A-Za-z0-9_-]+)[,:]', text)
                    if m_lead:
                        prev_assignee = m_lead.group(1)

                action_updates.append(ActionLifecycleUpdate(
                    id=f"upd_{uuid.uuid4().hex[:8]}",
                    task=task_name[0].upper() + task_name[1:] if task_name else "Transferred Deliverable",
                    update_type="HANDED_OFF",
                    speaker=speaker,
                    assignee=new_assignee,
                    previous_assignee=prev_assignee,
                    details=f"Ownership transferred from {prev_assignee} to {new_assignee}.",
                    turn_index=turn.turn_index,
                    verbatim_quote=text
                ))
                is_lifecycle_update = True

            elif re.search(modification_pattern, text, re.IGNORECASE):
                action_updates.append(ActionLifecycleUpdate(
                    id=f"upd_{uuid.uuid4().hex[:8]}",
                    task="Scope / Requirements Update",
                    update_type="MODIFIED",
                    speaker=speaker,
                    assignee=speaker_name,
                    details="Deliverable scope or technical specification was updated.",
                    turn_index=turn.turn_index,
                    verbatim_quote=text
                ))
                is_lifecycle_update = True

            if is_lifecycle_update:
                continue

            # 2. Check for Decisions (Sentence-level resolution, filtering out interrogatives and conversational chatter)
            sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', text) if s.strip()]
            for sent in sentences:
                if re.search(question_pattern, sent, re.IGNORECASE):
                    continue

                for pat, default_topic in decision_patterns:
                    m = re.search(pat, sent, re.IGNORECASE)
                    if m:
                        clean_stmt = sent
                        clean_stmt = re.sub(
                            r'^(?:(?:first|second|next)\s+big\s+item:?\s*|no,?\s+we\s+can\'t\s+do\s+that\.?\s*|given\s+.*?,?\s*so\s+|sam\s+was\s+asking\s+.*?,?\s*but\s+|we\s+committed\s+to\s+engineering\s+that\s+)',
                            '', clean_stmt, flags=re.IGNORECASE
                        ).strip()
                        if clean_stmt:
                            clean_stmt = clean_stmt[0].upper() + clean_stmt[1:]

                        t_lower = sent.lower()
                        topic = default_topic
                        if "postgres" in t_lower or "mongo" in t_lower or "database" in t_lower or "redis" in t_lower:
                            topic = "Database Architecture"
                        elif "release" in t_lower or "freeze" in t_lower or "launch" in t_lower or "date" in t_lower or "descope" in t_lower:
                            topic = "Release Timeline"
                        elif "auth" in t_lower or "security" in t_lower or "mfa" in t_lower:
                            topic = "Company Policy" if "policy" in t_lower else "Auth & Security"
                        elif "rest" in t_lower or "grpc" in t_lower or "graphql" in t_lower or "api" in t_lower:
                            topic = "API Architecture"

                        decisions.append(ExtractedDecision(
                            id=f"dec_{uuid.uuid4().hex[:8]}",
                            meeting_id=meeting_id,
                            topic=topic,
                            statement=clean_stmt or sent,
                            speaker=speaker,
                            turn_index=turn.turn_index,
                            verbatim_quote=sent,
                            status=DecisionStatus.ACTIVE
                        ))
                        break
                if any(d.turn_index == turn.turn_index for d in decisions):
                    break

            # 3. Check for NEW Action Items (Supports both Peer Commitments and Manager Monologue Directives)
            matched_action = False
            target_assignee = speaker_name
            task_raw = text

            # 3a. Check if Manager is assigning to a named person ("Rahul, please build...", "David could you look for...")
            non_assignee_tokens = {"we", "i", "you", "they", "he", "she", "it", "this", "that", "these", "those", "yes", "no", "well", "so", "but", "and", "if", "then", "what", "why", "how", "there", "here"}
            for pat in manager_directive_patterns:
                m_dir = re.search(pat, text, re.IGNORECASE)
                if m_dir:
                    groups = m_dir.groups()
                    g1, g2 = groups[0].strip(), groups[1].strip()
                    if re.match(r'^[A-Za-z0-9_-]+$', g2) and not re.match(r'^[A-Za-z0-9_-]+$', g1):
                        candidate = g2
                        candidate_task = g1
                    else:
                        candidate = g1
                        candidate_task = g2
                    if candidate.lower() in non_assignee_tokens:
                        continue
                    target_assignee = candidate
                    task_raw = candidate_task
                    matched_action = True
                    break

            # 3b. Check if speaker is committing self ("I will build...")
            if not matched_action and not text.strip().endswith('?'):
                for pat in action_patterns:
                    if re.search(pat, text, re.IGNORECASE):
                        matched_action = True
                        task_raw = text
                        break

            if matched_action:
                if target_assignee.lower() in ["speaker", "meeting audio", "unknown", ""]:
                    target_assignee = "Engineering"
                if not re.search(work_action_regex, task_raw, re.IGNORECASE):
                    continue

                clean_task = re.sub(action_lead_regex, '', task_raw, flags=re.IGNORECASE).strip()
                clean_task = re.sub(r'^(?:also\s+)', '', clean_task, flags=re.IGNORECASE).strip()
                if re.search(r'\b(?:taking ownership of|take ownership of)\b', task_raw, re.IGNORECASE) and not clean_task.lower().startswith("take ownership"):
                    clean_task = "Take ownership of " + clean_task

                deadline = "Next Sprint"
                dms = list(re.finditer(deadline_pattern, clean_task, re.IGNORECASE))
                if dms:
                    chosen_dm = dms[-1]
                    deadline = chosen_dm.group(1).strip()
                    clean_task = clean_task[:chosen_dm.start()].strip()

                clean_task = clean_task.rstrip(".,;? ")
                if clean_task:
                    clean_task = clean_task[0].upper() + clean_task[1:]

                action_items.append(ExtractedActionItem(
                    id=f"act_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    task=clean_task,
                    assignee=target_assignee,
                    deadline=deadline,
                    priority="high" if "freeze" in text.lower() or "urgent" in text.lower() else "medium",
                    turn_index=turn.turn_index,
                    verbatim_quote=text,
                    is_approved=True
                ))

        return decisions, action_items, action_updates

    async def _call_gemini_extractor(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str,
        api_key_override: Optional[str] = None,
    ) -> Tuple[List[ExtractedDecision], List[ExtractedActionItem], List[ActionLifecycleUpdate]]:
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if not effective_key:
            return [], [], []
        transcript_formatted = "\n".join([
            f"[{t.turn_index}] {t.speaker} ({t.timestamp}): {t.text}" for t in turns
        ])

        prompt = f"""
You are an expert executive meeting parser and action tracker.
Analyze the following diarized transcript and extract:
1. DECISIONS: Concrete team agreements, architectural choices, company policies, or hard release freeze dates.
   CRITICAL: Do NOT classify deliverable completions (e.g. "X is complete and merged") as decisions. Put them in action_updates!
2. ACTION ITEMS: Explicit NEW obligations and tasks assigned to individuals, with deadlines and priority.
3. ACTION UPDATES: Progress reports, closures/completions, handoffs/reassignments, or scope modifications on deliverables discussed in the meeting.
   - COMPLETED: Tasks declared finished, complete, deployed, or sandbox-verified (e.g., "Stripe webhook integration is 100% complete", "auth migration is complete and merged", "testing is complete with 98% coverage").
   - HANDED_OFF: Tasks transferred from one team member to another distinct team member. (Assignee must be different from previous_assignee).
   - MODIFIED: Scope or requirements changes discussed on a task.
   - PROGRESS: General progress on a running deliverable.

CRITICAL DEDUPLICATION RULE:
An utterance can be EITHER a new action_item OR an action_update, NEVER BOTH!
- If a speaker commits to doing something or takes initial ownership (e.g. "I am taking ownership of X by Thursday", "I will build Y"), put it in action_items. Do NOT put it in action_updates!
- HANDED_OFF in action_updates is strictly for when a deliverable changes hands between two distinct people (previous_assignee != assignee). If someone is just claiming a task for themselves initially, that is an action_item, NOT a handoff!

For each item, you must include the exact `turn_index` and `verbatim_quote` from the transcript.

TRANSCRIPT:
{transcript_formatted}

Respond ONLY with valid JSON in this format:
{{
  "decisions": [
    {{
      "topic": "Architecture | Auth | Release Timeline | Database | etc",
      "statement": "Canonical 1-sentence statement of decision",
      "speaker": "Name of speaker who declared/proposed it",
      "turn_index": 0,
      "verbatim_quote": "Exact spoken quote"
    }}
  ],
  "action_items": [
    {{
      "task": "Actionable task summary for NEW task",
      "assignee": "Person responsible",
      "deadline": "ISO date or relative date mentioned (e.g. 'Monday', 'Thursday' or '2026-11-15')",
      "priority": "low" | "medium" | "high" | "urgent",
      "turn_index": 1,
      "verbatim_quote": "Exact spoken quote"
    }}
  ],
  "action_updates": [
    {{
      "task": "Deliverable title/summary being updated or closed",
      "update_type": "COMPLETED" | "HANDED_OFF" | "MODIFIED" | "PROGRESS",
      "speaker": "Speaker reporting update",
      "assignee": "Current or new assignee responsible",
      "previous_assignee": "Previous assignee if transferred, otherwise null",
      "details": "1-sentence summary of status update",
      "turn_index": 2,
      "verbatim_quote": "Exact spoken quote"
    }}
  ]
}}
"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent?key={effective_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"response_mime_type": "application/json"}
        }
        async with httpx.AsyncClient(timeout=25.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                data = res.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text)
                
                decisions = [
                    ExtractedDecision(
                        id=f"dec_{uuid.uuid4().hex[:8]}",
                        meeting_id=meeting_id,
                        topic=d["topic"],
                        statement=d["statement"],
                        speaker=d["speaker"],
                        turn_index=d["turn_index"],
                        verbatim_quote=d["verbatim_quote"],
                        status=DecisionStatus.ACTIVE
                    ) for d in parsed.get("decisions", [])
                ]

                action_items = [
                    ExtractedActionItem(
                        id=f"act_{uuid.uuid4().hex[:8]}",
                        meeting_id=meeting_id,
                        task=a["task"],
                        assignee=a["assignee"],
                        deadline=a.get("deadline", "Next Sprint"),
                        priority=a.get("priority", "medium"),
                        turn_index=a["turn_index"],
                        verbatim_quote=a["verbatim_quote"],
                        is_approved=True
                    ) for a in parsed.get("action_items", [])
                ]

                action_updates = [
                    ActionLifecycleUpdate(
                        id=f"upd_{uuid.uuid4().hex[:8]}",
                        task=u["task"],
                        update_type=u.get("update_type", "COMPLETED"),
                        speaker=u.get("speaker", "Team Member"),
                        assignee=u.get("assignee", "Engineering"),
                        previous_assignee=u.get("previous_assignee"),
                        details=u.get("details", "Status update recorded in meeting."),
                        turn_index=u.get("turn_index", 0),
                        verbatim_quote=u.get("verbatim_quote", "")
                    ) for u in parsed.get("action_updates", [])
                ]

                return decisions, action_items, action_updates

        return [], [], []

    @staticmethod
    def _infer_topic(text: str, default: str = "Operations & Strategy") -> str:
        t_lower = (text or "").lower()
        if any(k in t_lower for k in ("postgres", "mongo", "database", "redis", "schema", "sql")):
            return "Database Architecture"
        if any(k in t_lower for k in ("release", "freeze", "launch", "deadline", "milestone", "descope", "sprint")):
            return "Release Timeline"
        if any(k in t_lower for k in ("auth", "security", "mfa", "jwt", "oauth", "login")):
            return "Company Policy" if "policy" in t_lower else "Auth & Security"
        if any(k in t_lower for k in ("rest", "grpc", "graphql", "api", "endpoint", "webhook")):
            return "API Architecture"
        if any(k in t_lower for k in ("stripe", "payment", "checkout", "billing", "pricing")):
            return "Payments & Billing"
        if any(k in t_lower for k in ("budget", "cost", "hiring", "policy")):
            return "Company Policy"
        return default

    async def extract_open_decisions(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str,
        existing_decisions: List[ExtractedDecision],
        existing_actions: List[ExtractedActionItem],
        people_profiles: Optional[List[Dict[str, Any]]] = None,
        allow_llm: bool = True,
        api_key_override: Optional[str] = None,
    ) -> List[OpenDecision]:
        """
        Extracts unresolved questions, open architectural trade-offs, and pending decisions
        ('decisions to be made') from the transcript, assigning a suggested domain owner when known.
        """
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if allow_llm and effective_key and turns:
            try:
                llm_items = await self._call_gemini_open_decisions(
                    turns, meeting_id, people_profiles=people_profiles, api_key_override=effective_key
                )
                if llm_items is not None:
                    return llm_items
            except Exception:
                pass

        return self._heuristic_open_decisions(
            turns=turns,
            meeting_id=meeting_id,
            existing_decisions=existing_decisions,
            existing_actions=existing_actions,
            people_profiles=people_profiles,
        )

    def _suggest_owner_for_topic(
        self,
        topic: str,
        text: str,
        people_profiles: Optional[List[Dict[str, Any]]],
    ) -> Optional[str]:
        if not people_profiles:
            return None
        haystack = f"{topic} {text}".lower()
        best_name = None
        best_score = 0
        for p in people_profiles:
            score = 0
            for dom in p.get("owned_domains") or []:
                dom_low = dom.lower()
                if dom_low in haystack or any(tok in haystack for tok in dom_low.split() if len(tok) > 2):
                    score += 3
            if p.get("authority_level") == "lead":
                score += 2
            elif p.get("authority_level") == "owner":
                score += 1
            if score > best_score and score >= 3:
                best_score = score
                best_name = p.get("name")
        return best_name

    def _heuristic_open_decisions(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str,
        existing_decisions: List[ExtractedDecision],
        existing_actions: List[ExtractedActionItem],
        people_profiles: Optional[List[Dict[str, Any]]] = None,
    ) -> List[OpenDecision]:
        open_items: List[OpenDecision] = []
        decided_turns = {d.turn_index for d in existing_decisions}
        action_turns = {a.turn_index for a in existing_actions}

        open_cues = re.compile(
            r'\b(should we|do we want to|which\s+\w+\s+should|open question|we need to decide|need a decision|pending decision|haven\'t decided|undecided|not sure if|tbd|up for debate|whether to|need sign[- ]off|who owns|who should own)\b',
            re.IGNORECASE,
        )
        filler_questions = re.compile(
            r'^(?:any comments|what do you think|does anyone have|can you hear|are we good|shall we|ready to|what do you mean|how are you|can i bring you in)\b',
            re.IGNORECASE,
        )

        for turn in turns:
            if turn.turn_index in decided_turns or turn.turn_index in action_turns:
                continue
            sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', turn.text) if s.strip()]
            for sent in sentences:
                if filler_questions.search(sent):
                    continue
                is_question = sent.endswith("?") and len(sent.split()) >= 5
                has_cue = bool(open_cues.search(sent))
                if not (has_cue or is_question):
                    continue
                # Skip polite manager requests like "David, could you look into X?"
                if re.match(r'^[A-Za-z0-9_-]+[,:\s]+(?:could|can|would)\s+you\b', sent, re.IGNORECASE):
                    continue

                topic = self._infer_topic(sent)
                options: List[str] = []
                m_vs = re.search(r'\b([A-Za-z0-9_.-]+(?:\s+[A-Za-z0-9_.-]+)?)\s+(?:or|vs\.?|versus)\s+([A-Za-z0-9_.-]+(?:\s+[A-Za-z0-9_.-]+)?)\b', sent, re.IGNORECASE)
                if m_vs:
                    opt1 = re.sub(r'^(?:adopt|use|using|choose|pick|keep|switch\s+to|stay\s+with|go\s+with)\s+', '', m_vs.group(1).strip(), flags=re.IGNORECASE).strip()
                    opt2 = re.sub(r'\s+(?:for|on|in|to|with|over|as|of)$', '', m_vs.group(2).strip(), flags=re.IGNORECASE).strip()
                    if opt1 and opt2 and opt1.lower() not in {"we", "they", "it", "this"} and opt2.lower() not in {"not", "what"}:
                        options = [opt1, opt2]

                urgency = "high" if any(k in sent.lower() for k in ("blocker", "urgent", "freeze", "deadline", "production", "security")) else "medium"
                suggested_owner = self._suggest_owner_for_topic(topic, sent, people_profiles)

                open_items.append(OpenDecision(
                    id=f"open_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    question=sent[0].upper() + sent[1:] if len(sent) > 1 else sent,
                    topic=topic,
                    options_discussed=options,
                    raised_by=turn.speaker,
                    suggested_owner=suggested_owner,
                    urgency=urgency,  # type: ignore
                    turn_index=turn.turn_index,
                    verbatim_quote=sent,
                    status="OPEN",
                ))
                break

        return open_items

    async def _call_gemini_open_decisions(
        self,
        turns: List[DiarizedTurn],
        meeting_id: str,
        people_profiles: Optional[List[Dict[str, Any]]] = None,
        api_key_override: Optional[str] = None,
    ) -> Optional[List[OpenDecision]]:
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if not effective_key:
            return None
        transcript_formatted = "\n".join(
            f"[{t.turn_index}] {t.speaker} ({t.timestamp}): {t.text}" for t in turns
        )
        owners_block = ""
        if people_profiles:
            owners_block = "\nKnown team roles & domains:\n" + "\n".join(
                f"- {p['name']} ({p.get('role', 'Contributor')}): {', '.join(p.get('owned_domains') or ['General'])}"
                for p in people_profiles[:20]
            )
        prompt = f"""
Identify ONLY unresolved decisions ("decisions to be made"), open architectural questions, or pending sign-offs from this transcript.
Ignore rhetorical small talk and ignore items already clearly decided or assigned as action items.
{owners_block}
TRANSCRIPT:
{transcript_formatted}

Respond ONLY with JSON:
{{
  "open_decisions": [
    {{
      "question": "Clear question or pending decision statement",
      "topic": "Database Architecture | API Architecture | Auth & Security | Release Timeline | Operations & Strategy",
      "options_discussed": ["Option A", "Option B"],
      "raised_by": "Speaker name",
      "suggested_owner": "Name of best person to decide or null",
      "urgency": "low" | "medium" | "high",
      "turn_index": 0,
      "verbatim_quote": "Exact quote"
    }}
  ]
}}
"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent?key={effective_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"response_mime_type": "application/json"},
        }
        async with httpx.AsyncClient(timeout=18.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                data = res.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text)
                return [
                    OpenDecision(
                        id=f"open_{uuid.uuid4().hex[:8]}",
                        meeting_id=meeting_id,
                        question=o["question"],
                        topic=o.get("topic", "Operations & Strategy"),
                        options_discussed=o.get("options_discussed") or [],
                        raised_by=o.get("raised_by", "Team Member"),
                        suggested_owner=o.get("suggested_owner"),
                        urgency=o.get("urgency", "medium"),
                        turn_index=int(o.get("turn_index", 0)),
                        verbatim_quote=o.get("verbatim_quote", o["question"]),
                        status="OPEN",
                    )
                    for o in parsed.get("open_decisions", [])
                ]
        return None

    def build_meeting_brief(
        self,
        title: str,
        date: str,
        turns: List[DiarizedTurn],
        decisions: List[ExtractedDecision],
        open_decisions: List[OpenDecision],
        action_items: List[ExtractedActionItem],
        action_updates: List[ActionLifecycleUpdate],
        conflicts: List[ConflictRecord],
    ) -> MeetingBrief:
        speakers = sorted({t.speaker.split("(")[0].strip() for t in turns if t.speaker})
        speaker_str = ", ".join(speakers[:8]) if speakers else "Team"
        unresolved_open = [o for o in open_decisions if o.status == "OPEN"]
        unresolved_conflicts = [c for c in conflicts if not c.resolved]

        summary_parts = [
            f"{title} ({date}) with {speaker_str} produced {len(decisions)} institutional decision(s), "
            f"{len(action_items)} action item(s), and {len(unresolved_open)} open decision(s) awaiting alignment."
        ]
        if unresolved_conflicts:
            summary_parts.append(
                f"Audit flagged {len(unresolved_conflicts)} cross-meeting collision(s) requiring governance resolution before dispatch."
            )
        elif conflicts:
            summary_parts.append(f"All {len(conflicts)} detected collision(s) have been resolved.")

        exec_summary = " ".join(summary_parts)

        md: List[str] = [
            f"# {title}",
            f"**Date**: {date} | **Participants**: {speaker_str}",
            "",
            "## Executive Summary",
            exec_summary,
            "",
        ]
        if conflicts:
            md.append("## Architectural & Policy Collisions")
            for c in conflicts:
                state = f"RESOLVED ({c.resolution_choice})" if c.resolved else "UNRESOLVED"
                md.append(f"- **[{c.conflict_type.value}] ({state})**: {c.reasoning}")
            md.append("")
        if open_decisions:
            md.append("## Decisions to Be Made (Open)")
            for o in open_decisions:
                owner_tag = f" — Suggested owner: **{o.suggested_owner}**" if o.suggested_owner else ""
                opts = f" (Options: {', '.join(o.options_discussed)})" if o.options_discussed else ""
                md.append(f"- [{o.status}] **{o.question}**{opts} — *{o.topic}*{owner_tag}")
            md.append("")
        if decisions:
            md.append("## Institutional Decisions")
            for d in decisions:
                md.append(f"- **[{d.topic}]** {d.statement} *(by {d.speaker})*")
            md.append("")
        if action_items:
            md.append("## Action Commitments")
            for a in action_items:
                md.append(f"- **{a.assignee}**: {a.task} *(Due: {a.deadline or 'TBD'} · Priority: {a.priority})*")
            md.append("")
        if action_updates:
            md.append("## Deliverable Lifecycle Updates")
            for u in action_updates:
                md.append(f"- **[{u.update_type}]** {u.task} — {u.details}")
            md.append("")

        return MeetingBrief(
            executive_summary=exec_summary,
            ratified_decisions_count=len(decisions),
            open_decisions_count=len(unresolved_open),
            action_items_count=len(action_items),
            conflicts_count=len(conflicts),
            markdown_notes="\n".join(md).strip(),
        )

extractor_service = ExtractorService()
