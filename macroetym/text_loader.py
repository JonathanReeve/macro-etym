import os
import glob
import re
import base64
from pathlib import Path

class TextLoader:
    BOOKS = [
        {
            'id': 'pride-and-prejudice',
            'title': 'Pride and Prejudice',
            'author': 'Jane Austen',
            'repo_dir': 'texts/jane-austen_pride-and-prejudice'
        },
        {
            'id': 'a-tale-of-two-cities',
            'title': 'A Tale of Two Cities',
            'author': 'Charles Dickens',
            'repo_dir': 'texts/charles-dickens_a-tale-of-two-cities'
        },
        {
            'id': 'moby-dick',
            'title': 'Moby-Dick',
            'author': 'Herman Melville',
            'repo_dir': 'texts/herman-melville_moby-dick'
        },
        {
            'id': 'tarzan-of-the-apes',
            'title': 'Tarzan of the Apes',
            'author': 'Edgar Rice Burroughs',
            'repo_dir': 'texts/edgar-rice-burroughs_tarzan-of-the-apes'
        },
        {
            'id': 'the-magnificent-ambersons',
            'title': 'The Magnificent Ambersons',
            'author': 'Booth Tarkington',
            'repo_dir': 'texts/booth-tarkington_the-magnificent-ambersons'
        }
    ]

    @classmethod
    def get_texts_dir(cls):
        """
        Resolves the directory containing preloaded texts/ebooks.
        Checks MACROETYM_TEXTS_DIR first, then ./texts, then /var/lib/macroetym/texts.
        """
        env_dir = os.environ.get("MACROETYM_TEXTS_DIR")
        if env_dir:
            return env_dir
        if os.path.isdir("texts"):
            return "texts"
        if os.path.isdir("/var/lib/macroetym/texts"):
            return "/var/lib/macroetym/texts"
        return "texts"

    @classmethod
    def resolve_repo_dir(cls, repo_dir):
        if os.path.isabs(repo_dir) or os.path.exists(repo_dir):
            return repo_dir
        rel_sub = repo_dir[len("texts/"):] if repo_dir.startswith("texts/") else repo_dir
        return os.path.join(cls.get_texts_dir(), rel_sub)

    @classmethod
    def _load_cover_thumbnail_data_uri(cls, resolved_dir, max_size=(260, 390), quality=78):
        """
        Returns a lightweight (~12-18 KB) JPEG thumbnail data URI for the book cover
        instead of inlining multi-megabyte raw cover.svg files over Streamlit's WebSocket.
        """
        jpg_path = os.path.join(resolved_dir, 'images', 'cover.jpg')
        svg_path = os.path.join(resolved_dir, 'src', 'epub', 'images', 'cover.svg')

        if os.path.exists(jpg_path):
            try:
                import io
                from PIL import Image
                with Image.open(jpg_path) as im:
                    im = im.convert('RGB')
                    im.thumbnail(max_size, Image.Resampling.LANCZOS)
                    buf = io.BytesIO()
                    im.save(buf, format='JPEG', quality=quality, optimize=True)
                    b64 = base64.b64encode(buf.getvalue()).decode('ascii')
                    return f'data:image/jpeg;base64,{b64}'
            except Exception:
                with open(jpg_path, 'rb') as f:
                    b64 = base64.b64encode(f.read()).decode('ascii')
                    return f'data:image/jpeg;base64,{b64}'

        if os.path.exists(svg_path):
            with open(svg_path, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode('ascii')
                return f'data:image/svg+xml;base64,{b64}'
        return None

    @classmethod
    def get_books_metadata(cls):
        res = []
        for b in cls.BOOKS:
            resolved_dir = cls.resolve_repo_dir(b['repo_dir'])
            data_uri = cls._load_cover_thumbnail_data_uri(resolved_dir)
            res.append({
                'id': b['id'],
                'title': b['title'],
                'author': b['author'],
                'repo_dir': resolved_dir,
                'available': os.path.isdir(os.path.join(resolved_dir, 'src', 'epub', 'text')),
                'cover_data_uri': data_uri
            })
        return res

    @classmethod
    def natural_sort_key(cls, s):
        return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s)]

    @classmethod
    def load_chapters_from_repo(cls, repo_dir):
        txt_dir = os.path.join(repo_dir, 'src', 'epub', 'text')
        if not os.path.exists(txt_dir):
            return []
        
        xhtml_files = glob.glob(os.path.join(txt_dir, '*.xhtml'))
        chap_files = [f for f in xhtml_files if 'chapter-' in os.path.basename(f)]
        chap_files = sorted(chap_files, key=cls.natural_sort_key)
        
        chapters = []
        for idx, filepath in enumerate(chap_files):
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()
            
            headers = re.findall(r'<h[1-6][^>]*>(.*?)</h[1-6]>', content, re.DOTALL | re.IGNORECASE)
            clean_headers = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', h)).strip() for h in headers]
            clean_headers = [h for h in clean_headers if h]
            
            # Extract body or section content and preserve paragraph breaks
            body_match = re.search(r'<section[^>]*>(.*?)</section>', content, re.DOTALL | re.IGNORECASE)
            if not body_match:
                body_match = re.search(r'<body[^>]*>(.*?)</body>', content, re.DOTALL | re.IGNORECASE)
            raw_body = body_match.group(1) if body_match else content
            # Remove hgroup/headers from body text so title isn't glued to paragraph
            raw_body = re.sub(r'<hgroup[^>]*>.*?</hgroup>', '\n\n', raw_body, flags=re.DOTALL | re.IGNORECASE)
            raw_body = re.sub(r'<h[1-6][^>]*>.*?</h[1-6]>', '\n\n', raw_body, flags=re.DOTALL | re.IGNORECASE)
            # Replace paragraph/blockquote closing tags with double newlines
            text = re.sub(r'</(?:p|blockquote|div|section|li)>', '\n\n', raw_body, flags=re.IGNORECASE)
            text = re.sub(r'<[^>]+>', ' ', text)
            text = re.sub(r'&(#\d+|#x[0-9a-fA-F]+|[a-zA-Z]+);', ' ', text)
            # Normalize horizontal whitespace while preserving double newlines
            paragraphs = [re.sub(r'\s+', ' ', p).strip() for p in re.split(r'\n\s*\n', text)]
            paragraphs = [p for p in paragraphs if p]
            text = '\n\n'.join(paragraphs)

            title = ' - '.join(clean_headers) if clean_headers else f'Chapter {idx+1}'
            chapters.append({
                'index': idx + 1,
                'title': title,
                'filename': os.path.basename(filepath),
                'text': text,
                'word_count': len(text.split())
            })
        return chapters

    @classmethod
    def split_plain_text_by_chapters(cls, text):
        pattern = r'(?=(?:^|\n)\s*(?:CHAPTER|Chapter|Ｉ|ＩＩ|ＩＩＩ|ＩＶ|Ｖ)\s+(?:[0-9]+|[IVXLCDM]+)[\s\.\:\-]*)'
        parts = re.split(pattern, text)
        chapters = []
        for idx, p in enumerate(parts):
            p_clean = p.strip()
            if not p_clean:
                continue
            first_line = p_clean.split('\n')[0].strip()
            title = first_line if len(first_line) < 60 else f"Chapter {idx+1}"
            chapters.append({
                'index': idx + 1,
                'title': title,
                'text': p_clean,
                'word_count': len(p_clean.split())
            })
        return chapters if len(chapters) > 1 else [{'index': 1, 'title': 'Full Text', 'text': text, 'word_count': len(text.split())}]

    @classmethod
    def split_text_by_windows(cls, text, window_size=500):
        words = text.split()
        if not words:
            return []
        chunks = []
        for i in range(0, len(words), window_size):
            chunk_words = words[i:i+window_size]
            chunk_text = ' '.join(chunk_words)
            chunk_num = (i // window_size) + 1
            chunks.append({
                'index': chunk_num,
                'title': f'Chunk {chunk_num} ({i+1}-{i+len(chunk_words)})',
                'text': chunk_text,
                'word_count': len(chunk_words)
            })
        return chunks

    @classmethod
    def truncate_words(cls, text, max_words=2000):
        """
        Truncates text to approximately max_words while preserving paragraph breaks.
        """
        if not text:
            return text
        paragraphs = re.split(r'\n\s*\n', text)
        collected = []
        word_count = 0
        for p in paragraphs:
            p_words = p.split()
            if not p_words:
                continue
            if word_count + len(p_words) <= max_words:
                collected.append(p.strip())
                word_count += len(p_words)
            else:
                remaining = max_words - word_count
                if remaining > 0:
                    collected.append(' '.join(p_words[:remaining]))
                break
        return '\n\n'.join(collected)

    @classmethod
    def get_book_by_id_or_title(cls, query):
        q = query.strip().lower()
        for b in cls.BOOKS:
            if b['id'].lower() == q or b['title'].lower() == q or os.path.basename(b['repo_dir']).lower() == q:
                return {**b, 'repo_dir': cls.resolve_repo_dir(b['repo_dir'])}
        return None

    @classmethod
    def prepare_text_item(cls, title, chapters=None, raw_text=None, truncate_mode="Truncate to first 2000 words", division_mode="Don't divide"):
        """
        Applies truncation first (Don't truncate, Truncate to first chapter, Truncate to first 2000 words),
        then applies division (Don't divide, Divide by chapter, Divide by 500-word window).
        """
        if chapters is None:
            chapters = cls.split_plain_text_by_chapters(raw_text or "")

        # 1. Apply Truncation
        if truncate_mode == "Truncate to first chapter":
            chapters = chapters[:1] if chapters else []
            full_text = chapters[0]['text'] if chapters else ""
        elif truncate_mode == "Truncate to first 2000 words":
            # Truncate chapters up to 2000 words total
            trunc_chapters = []
            words_rem = 2000
            for ch in chapters:
                if words_rem <= 0:
                    break
                ch_words = len(ch['text'].split())
                if ch_words <= words_rem:
                    trunc_chapters.append(ch)
                    words_rem -= ch_words
                else:
                    t_txt = cls.truncate_words(ch['text'], words_rem)
                    trunc_chapters.append({
                        **ch,
                        'text': t_txt,
                        'word_count': len(t_txt.split())
                    })
                    words_rem = 0
            chapters = trunc_chapters
            full_text = '\n\n'.join(c['text'] for c in chapters)
        else:
            # Don't truncate
            full_text = '\n\n'.join(c['text'] for c in chapters) if chapters else (raw_text or "")

        # 2. Apply Division
        if division_mode == "Divide by chapter":
            return {
                'title': title,
                'divided': True,
                'segments': chapters,
                'text': full_text
            }
        elif division_mode == "Divide by 500-word window":
            chunks = cls.split_text_by_windows(full_text, 500)
            return {
                'title': title,
                'divided': True,
                'segments': chunks,
                'text': full_text
            }
        else:
            return {
                'title': title,
                'divided': False,
                'text': full_text
            }
