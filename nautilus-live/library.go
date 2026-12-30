package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	_ "embed"
	"encoding/hex"
	"encoding/json"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"
)

//go:embed library.html
var libraryPage []byte

// Library shows a store in a browser. It only reads, and only this computer can reach it.
type Library struct {
	Path string // the log
	Told []byte // the whole log, if it isn't in a file

	mu    sync.Mutex
	world *World
	chain Chain
	tail  *Tail
	host  string
	key   string // only the page we served knows it
	work  Worker
	doing string // what the worker is at, and for which shell
	about string
	said  string // how that went, if it went wrong
	turns int    // counts what the log doesn't
	start string // tells one run of the app from the next
	lost  int    // lines that can't be read
}

func (l *Library) serve() (string, error) {
	at, err := net.Listen("tcp", "127.0.0.1:8717") // the same each time if it can be, so that it can be bookmarked
	if err != nil {
		if at, err = net.Listen("tcp", "127.0.0.1:0"); err != nil {
			return "", err
		}
	}
	l.host = at.Addr().String()
	secret := make([]byte, 16)
	if _, err := rand.Read(secret); err != nil {
		return "", err
	}
	l.key, l.work.Store = hex.EncodeToString(secret), filepath.Dir(l.Path)
	l.start = strconv.FormatInt(time.Now().UnixNano(), 36)
	go http.Serve(at, l)
	return "http://" + l.host + "/", nil
}

var hexSHA = regexp.MustCompile(`^[0-9a-f]{64}$`)

func (l *Library) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	h := w.Header()
	h.Set("Cache-Control", "no-store")
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Referrer-Policy", "no-referrer")
	h.Set("Cross-Origin-Resource-Policy", "same-origin")
	// Pages are other people's text. Nothing on this one is loaded from elsewhere, or sent anywhere.
	h.Set("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
	// A web page elsewhere could give its own name this address, and read along. The name would show.
	if r.Host != l.host {
		http.Error(w, "this is only for this computer", http.StatusForbidden)
		return
	}
	if does := map[string]http.HandlerFunc{"/refresh": l.refresh, "/ask": l.ask, "/stop": l.stop}[r.URL.Path]; does != nil && r.Method == http.MethodPost {
		// These run things, and cost something, so only the page we served can ask for them.
		if l.Told != nil || subtle.ConstantTimeCompare([]byte(r.Header.Get("X-Nautilus-Key")), []byte(l.key)) != 1 {
			http.Error(w, "not from here", http.StatusForbidden)
			return
		}
		does(w, r)
		return
	}
	if r.Method != http.MethodGet {
		http.Error(w, "this only shows things", http.StatusMethodNotAllowed)
		return
	}
	switch {
	case r.URL.Path == "/":
		h.Set("Content-Type", "text/html; charset=utf-8")
		w.Write(bytes.Replace(libraryPage, []byte("KEY-GOES-HERE"), []byte(l.key), 1))
	case r.URL.Path == "/data":
		l.mu.Lock()
		defer l.mu.Unlock()
		if err := l.catchUp(); err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		if said, done := l.work.poll(); done {
			l.doing, l.said = "", said
			l.turns++
		}
		if r.URL.Query().Get("seen") == l.seen() {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		h.Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(l.catalogue())
	case r.URL.Path == "/steps":
		l.mu.Lock()
		defer l.mu.Unlock()
		if err := l.catchUp(); err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		p := l.world.Places[r.URL.Query().Get("shell")]
		if p == nil {
			http.Error(w, "there is no such shell", http.StatusNotFound)
			return
		}
		h.Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(p.told())
	case r.URL.Path == "/page":
		sha := r.URL.Query().Get("sha")
		if !hexSHA.MatchString(sha) {
			http.Error(w, "no such edition", http.StatusNotFound)
			return
		}
		text, err := os.ReadFile(filepath.Join(filepath.Dir(l.Path), "pages", sha+".md"))
		if err != nil {
			http.Error(w, "no copy was kept", http.StatusNotFound)
			return
		}
		sum := sha256.Sum256(text)
		if hex.EncodeToString(sum[:]) != sha {
			h.Set("X-Altered", "yes")
		}
		h.Set("Content-Type", "text/plain; charset=utf-8")
		w.Write(text)
	default:
		http.NotFound(w, r)
	}
}

func (l *Library) seen() string {
	return l.start + "." + strconv.Itoa(l.chain.N) + "." + strconv.Itoa(l.turns) + "." + strconv.Itoa(l.lost)
}

var models = map[string]bool{"haiku": true, "sonnet": true, "opus": true}

// ask has a question looked into, as "nautilus ask" does. What comes of it arrives through the log.
func (l *Library) ask(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Question, Model string
		Pages           int
	}
	if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 10_000)).Decode(&q); err != nil {
		http.Error(w, "that wasn't a question", http.StatusBadRequest)
		return
	}
	// Not clean: that is for a terminal, and would take the vowels out of Hindi or Thai.
	q.Question = strings.Join(strings.Fields(strings.Map(func(r rune) rune {
		if unicode.IsControl(r) {
			return ' '
		}
		return r
	}, strings.ToValidUTF8(q.Question, ""))), " ")
	if n := len([]rune(q.Question)); n == 0 || n > 500 || q.Pages < 1 || q.Pages > 20 || !models[q.Model] {
		http.Error(w, "a question can be up to 500 characters, with 1 to 20 pages", http.StatusBadRequest)
		return
	}
	l.mu.Lock()
	defer l.mu.Unlock()
	l.work.Pages, l.work.Model = q.Pages, q.Model
	if err := l.work.ask(q.Question); err != nil {
		http.Error(w, clean(err.Error()), http.StatusConflict)
		return
	}
	l.doing, l.about, l.said = "asking", q.Question, ""
	l.turns++
	w.WriteHeader(http.StatusAccepted)
	json.NewEncoder(w).Encode(M{"turn": l.turns}) // what the page knew before that says nothing about this
}

// stop ends whatever is being done. What it has put on record stays.
func (l *Library) stop(w http.ResponseWriter, r *http.Request) {
	go l.work.stop()
	w.WriteHeader(http.StatusAccepted)
}

// refresh has the pages behind one shell fetched again.
func (l *Library) refresh(w http.ResponseWriter, r *http.Request) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.catchUp(); err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	name, check := r.URL.Query().Get("shell"), r.URL.Query().Get("only") == "check"
	if l.world.Places[name] == nil {
		http.Error(w, "there is no such shell", http.StatusNotFound)
		return
	}
	if err := l.work.refresh(name, check); err != nil {
		http.Error(w, clean(err.Error()), http.StatusConflict)
		return
	}
	l.doing, l.about, l.said = map[bool]string{true: "checking", false: "reading"}[check], name, ""
	l.turns++
	w.WriteHeader(http.StatusAccepted)
}

func (l *Library) catchUp() error {
	if l.tail == nil {
		l.tail, l.world, l.chain = &Tail{Path: l.Path, Told: l.Told}, newWorld(), Chain{}
		l.lost = 0
	}
	events, bad, err := l.tail.read()
	if err == errRewritten {
		l.tail = nil
		return l.catchUp()
	}
	l.lost += bad
	for _, e := range events {
		l.chain.add(e)
		l.world.apply(e, 0)
	}
	return err
}

type M = map[string]any

// told is the life of a shell, a step at a time.
func (p *Place) told() []M {
	out := []M{}
	for _, s := range p.Steps {
		said, facts := []M{}, []M{}
		for _, x := range s.Said {
			said = append(said, M{"who": x.Who, "key": x.Key, "value": x.Value, "given": given(x.Given), "at": x.At,
				"never": x.Never, "ended": x.Ended, "same_as": x.SameAs})
		}
		for _, f := range s.Facts {
			facts = append(facts, M{"id": f.id, "key": f.Key, "value": f.Value, "given": f.Given, "start": f.Start, "end": f.End, "by": f.By})
		}
		out = append(out, M{"ts": s.TS, "why": s.Why, "said": said, "facts": facts, "open": some(s.Open), "shut": some(s.Shut),
			"gone": some(s.Gone), "fight": some(s.Fight), "settle": some(s.Settle)})
	}
	return out
}

func some(ids []int) []int { return append([]int{}, ids...) }

// atWork is how far the question that was asked here has come. Others can be asked elsewhere meanwhile.
func (l *Library) atWork() M {
	p := l.world.questions[clean(l.about)]
	if p == nil {
		return nil
	}
	pages := []M{}
	for _, x := range p.Pages {
		if !x.Now { // from another question
			continue
		}
		pages = append(pages, M{"title": x.Title, "state": x.State, "facts": x.Facts, "why": x.Why})
	}
	return M{"name": p.Name, "question": p.Question, "stage": p.Stage, "failed": p.Failed, "pages": pages, "kept": len(p.Claims) > 0}
}

// catalogue is everything the page shows, apart from the text of the pages.
func (l *Library) catalogue() M {
	shells, books := []M{}, map[string]M{}
	order := []string{}
	book := func(url, title string) string {
		id := url
		if id == "" {
			id = "by:" + title
		}
		if books[id] == nil {
			editions := []M{}
			for _, e := range l.world.Editions[url] {
				editions = append(editions, M{"sha": e.SHA, "read": e.Read, "chars": e.Chars})
			}
			if len(editions) == 0 { // somebody who said something, and no page
				editions = append(editions, M{"sha": "", "read": "", "chars": 0})
			}
			seen := []M{}
			for _, s := range l.world.Seen[url] {
				seen = append(seen, M{"sha": s.SHA, "read": s.Read})
			}
			books[id] = M{"id": id, "url": url, "title": title, "editions": editions, "seen": seen, "gone": l.world.Gone[url]}
			order = append(order, id)
		}
		return id
	}
	for _, name := range l.world.Order {
		p := l.world.Places[name]
		if len(p.Claims) == 0 {
			continue
		}
		// While there is no new answer, the one from before stays, along with what was known about it.
		from, earlier := p, p.Stage != "" || p.Failed != ""
		if len(p.Answer) == 0 && p.before != nil {
			from, earlier = p.before, true
		}
		doubted := map[string]bool{}
		for _, s := range from.Rests {
			doubted[fold(s.Key)+"\x00"+fold(s.Value)+"\x00"+fold(given(s.Given))] = s.Unconfirmed
		}
		keys := []M{}
		for _, k := range p.Keys {
			facts := []M{}
			add := func(f Fact, state string) {
				voices := []M{}
				seen := map[string]bool{}
				for _, h := range p.voices(f) {
					id := h.Who + "\x00" + h.SHA + "\x00" + h.Quote + "\x00" + strconv.FormatBool(h.Never) + strconv.FormatBool(h.Ended)
					if seen[id] {
						continue
					}
					seen[id] = true
					title := h.Title
					if title == "" {
						title = h.Who
					}
					voices = append(voices, M{"book": book(h.URL, title), "sha": h.SHA, "who": h.Who, "at": h.At, "value": h.Value,
						"quote": h.Quote, "because": h.Because, "note": h.Note, "never": h.Never, "ended": h.Ended})
					had := map[string]bool{h.SHA: true}
					for _, x := range l.world.again[h.Claim] {
						if !had[x.SHA] {
							had[x.SHA] = true
							voices = append(voices, M{"book": book(h.URL, title), "sha": x.SHA, "who": h.Who, "at": x.At, "value": h.Value,
								"quote": x.Quote, "because": h.Because, "note": h.Note, "never": false, "ended": false})
						}
					}
				}
				facts = append(facts, M{"value": f.Value, "given": f.Given, "state": state, "start": f.Start, "end": f.End, "by": f.By,
					"doubted": doubted[fold(f.Key)+"\x00"+fold(f.Value)+"\x00"+fold(f.Given)], "voices": voices})
			}
			for _, f := range p.open() {
				if fold(f.Key) == fold(k) {
					add(f, map[bool]string{true: "disputed", false: "now"}[f.Disputed])
				}
			}
			for _, f := range p.sealed(k) {
				add(f, "past")
			}
			for _, f := range p.struckOut(k) {
				add(f, "never")
			}
			if len(facts) > 0 {
				keys = append(keys, M{"name": k, "facts": facts})
			}
		}
		for _, x := range p.Pages { // read, though nothing came of it
			if x.State == "read" && x.URL != "" {
				book(x.URL, x.Title)
			}
		}
		answer := []M{}
		for _, a := range from.Answer {
			answer = append(answer, M{"part": a.Part, "text": a.Text, "cites": a.Cites, "worked_out": a.WorkedOut})
		}
		rests := []M{}
		for _, s := range from.Rests {
			rests = append(rests, M{"key": s.Key, "value": s.Value, "given": given(s.Given)})
		}
		shells = append(shells, M{"name": name, "question": p.Question, "stage": p.Stage, "answer": answer, "rests": rests,
			"missing": from.Missing, "failed": p.Failed, "earlier": earlier, "answered": from.Answered, "keys": keys})
	}
	stacks := []M{}
	for _, id := range order {
		stacks = append(stacks, books[id])
	}
	return M{"seen": l.seen(), "start": l.start, "events": l.chain.N, "doing": l.doing, "about": clean(l.about), "turn": l.turns, "said": clean(l.said), "fixed": l.Told != nil, "broken": l.chain.Bad, "lost": l.lost, "work": l.atWork(), "shells": shells, "books": stacks}
}
