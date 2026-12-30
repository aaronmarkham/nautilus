package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"unicode"
)

// Event is one line of the log. Raw keeps every field, for checking its hash.
type Event struct {
	Type    string   `json:"type"`
	TS      string   `json:"ts"`
	Agent   string   `json:"agent_id"`
	Hash    string   `json:"hash"`
	Prev    *string  `json:"prev_event_hash"`
	Entity  string   `json:"entity"`
	Said    []Said   `json:"said"`
	Changes []Change `json:"changes"`
	Means   []Said   `json:"meanings"` // values that count as something else since the rules changed
	By      string   `json:"resolved_by"`
	Helped  *bool    `json:"helped"`
	New     int      `json:"new"`
	Because string   `json:"because"`
	File    string   `json:"file"` // the rules file that changed the rules

	// What nautilus ask says about its work.
	Question string      `json:"question"`
	Name     string      `json:"name"`
	Phrase   string      `json:"phrase"`
	Why      string      `json:"why"`
	URL      string      `json:"url"`
	Title    string      `json:"title"`
	Chars    int         `json:"chars"`
	Changed  bool        `json:"changed"`
	SHA      string      `json:"sha256"`
	At       string      `json:"at"`
	Seconds  int         `json:"seconds"`
	Keys     []string    `json:"keys"`
	Missing  []string    `json:"missing"`
	Found    []Link      `json:"found"`
	Pages    []Link      `json:"pages"`
	Quotes   []Quote     `json:"quotes"`
	Refused  []Quote     `json:"refused"`
	Again    bool        `json:"again"` // these were counted when they were first read
	Lines    []AnswerRow `json:"lines"`
	Facts    []Said      `json:"facts"`
	Raw      map[string]any
}

type Link struct{ Title, URL string }

type Quote struct {
	Claim, Quote, Because, Note, Key, Value string
}

type AnswerRow struct {
	Part, Text string
	Cites      []int
	WorkedOut  bool `json:"worked_out"`
}

type Said struct {
	Claim       string            `json:"claim"`
	SameAs      string            `json:"same_as"`
	Key         string            `json:"key"`
	Value       string            `json:"value"`
	Given       map[string]string `json:"given"`
	At          string            `json:"at"`
	Who         string            `json:"who"`
	Source      string            `json:"source"`
	Canonical   string            `json:"canonical"` // what the value counts as, if that isn't plain to see
	Never       bool              `json:"never"`
	Ended       bool              `json:"ended"`
	Verdict     string            `json:"verdict"`
	Unconfirmed bool              `json:"unconfirmed"`
}

type Change struct {
	What       string            `json:"what"`
	Key        string            `json:"key"`
	Value      string            `json:"value"`
	Canonical  string            `json:"canonical"`
	Given      map[string]string `json:"given"`
	Since      *string           `json:"since"`
	At         string            `json:"at"`
	Why        string            `json:"why"`
	ReplacedBy string            `json:"replaced_by"`
	Was        string            `json:"was"` // how it was worded before
	Who        []string          `json:"who"`
	Took       *[]string         `json:"took"`
}

func parse(line []byte) (Event, error) {
	var e Event
	// Events have fields of the same name that hold different things. One that doesn't fit is left
	// empty: the event still counts, and its hash is checked from Raw, which has everything.
	var misfit *json.UnmarshalTypeError
	if err := json.Unmarshal(line, &e); err != nil && !errors.As(err, &misfit) {
		return e, err
	}
	d := json.NewDecoder(bytes.NewReader(line))
	d.UseNumber() // so that numbers keep the digits that were hashed
	return e, d.Decode(&e.Raw)
}

// canonical writes JSON the way Spiritwriter does before hashing: sorted keys, no spaces, UTF-8.
func canonical(w *bytes.Buffer, v any) {
	switch v := v.(type) {
	case nil:
		w.WriteString("null")
	case bool:
		fmt.Fprint(w, v)
	case json.Number:
		w.WriteString(v.String())
	case string:
		w.WriteByte('"')
		for _, r := range v {
			switch {
			case r == '"' || r == '\\':
				w.WriteByte('\\')
				w.WriteRune(r)
			case r == '\n':
				w.WriteString(`\n`)
			case r == '\r':
				w.WriteString(`\r`)
			case r == '\t':
				w.WriteString(`\t`)
			case r == '\b':
				w.WriteString(`\b`)
			case r == '\f':
				w.WriteString(`\f`)
			case r < 0x20:
				fmt.Fprintf(w, `\u%04x`, r)
			default:
				w.WriteRune(r)
			}
		}
		w.WriteByte('"')
	case []any:
		w.WriteByte('[')
		for i, x := range v {
			if i > 0 {
				w.WriteByte(',')
			}
			canonical(w, x)
		}
		w.WriteByte(']')
	case map[string]any:
		keys := make([]string, 0, len(v))
		for k := range v {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		w.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				w.WriteByte(',')
			}
			canonical(w, k)
			w.WriteByte(':')
			canonical(w, v[k])
		}
		w.WriteByte('}')
	}
}

// Chain checks that each event is what was hashed, and follows the one before.
type Chain struct {
	last  string
	N     int
	Bad   int // the first event that doesn't fit, counting from 1
	begun bool
}

func (c *Chain) add(e Event) {
	c.N++
	body := make(map[string]any, len(e.Raw))
	for k, v := range e.Raw {
		if k != "hash" && k != "sig" {
			body[k] = v
		}
	}
	var b bytes.Buffer
	canonical(&b, body)
	sum := sha256.Sum256(b.Bytes())
	prev := ""
	if e.Prev != nil {
		prev = *e.Prev
	}
	if c.Bad == 0 && (hex.EncodeToString(sum[:]) != e.Hash || prev != c.last) {
		c.Bad = c.N
	}
	c.last = e.Hash
}

// Tail reads whole lines from a file as it grows. A line still being written waits for its end.
type Tail struct {
	Path string
	Told []byte // the whole log, if it isn't in a file
	off  int64
	rest []byte
}

var errRewritten = errors.New("the log got shorter, so it was started again")

func (t *Tail) read() ([]Event, int, error) {
	if t.Told != nil {
		got := t.Told[t.off:]
		t.off = int64(len(t.Told))
		events, bad := t.take(got)
		return events, bad, nil
	}
	f, err := os.Open(t.Path)
	if errors.Is(err, os.ErrNotExist) {
		return nil, 0, nil // nothing has happened yet
	}
	if err != nil {
		return nil, 0, err
	}
	defer f.Close()
	if st, err := f.Stat(); err == nil && st.Size() < t.off {
		t.off, t.rest = 0, nil
		return nil, 0, errRewritten
	}
	if _, err := f.Seek(t.off, io.SeekStart); err != nil {
		return nil, 0, err
	}
	got, err := io.ReadAll(f)
	if err != nil {
		return nil, 0, err
	}
	t.off += int64(len(got))
	events, bad := t.take(got)
	return events, bad, nil
}

func (t *Tail) take(got []byte) ([]Event, int) {
	data := append(t.rest, got...)
	end := bytes.LastIndexByte(data, '\n') + 1
	t.rest = append([]byte(nil), data[end:]...)
	var events []Event
	bad := 0
	for _, line := range bytes.Split(data[:end], []byte("\n")) {
		if len(bytes.TrimSpace(line)) == 0 {
			continue
		}
		if e, err := parse(line); err == nil {
			events = append(events, e)
		} else {
			bad++
		}
	}
	return events, bad
}

// logPath takes a store or the log itself.
func logPath(p string) string {
	if strings.HasSuffix(p, ".jsonl") {
		return p
	}
	return filepath.Join(p, "nautilus-log.jsonl")
}

// clean makes text from the log safe to print. Agents wrote it, so it could hold codes that drive the terminal.
func clean(s string) string {
	return strings.Map(func(r rune) rune {
		if r == '\n' || r == '\t' {
			return ' '
		}
		if unicode.IsControl(r) || unicode.In(r, unicode.Cf, unicode.Co, unicode.Mn, unicode.Me) || r == unicode.ReplacementChar {
			return -1
		}
		return r
	}, s)
}
