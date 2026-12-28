package main

import (
	"fmt"
	"math"
	"strings"
	"unicode"
)

type RGB [3]float64

func (a RGB) mix(b RGB, t float64) RGB {
	t = math.Max(0, math.Min(1, t))
	return RGB{a[0] + (b[0]-a[0])*t, a[1] + (b[1]-a[1])*t, a[2] + (b[2]-a[2])*t}
}

func (a RGB) times(t float64) RGB { return RGB{a[0] * t, a[1] * t, a[2] * t} }

type cell struct {
	r      rune // 0 is the second half of a wide character
	fg, bg RGB
	bold   bool
}

// Canvas is a grid of characters. The picture is painted in half characters, so its pixels are square.
type Canvas struct {
	W, H  int
	cells []cell
	Color int // 24 (true colour), 8 (256 colours) or 0
}

func newCanvas(w, h, color int) *Canvas {
	c := &Canvas{W: w, H: h, Color: color, cells: make([]cell, w*h)}
	for i := range c.cells {
		c.cells[i] = cell{r: ' ', bg: sea, fg: ink}
	}
	return c
}

// pixel paints the upper or lower half of a character. y counts halves.
func (c *Canvas) pixel(x, y int, col RGB) {
	if x < 0 || y < 0 || x >= c.W || y >= c.H*2 {
		return
	}
	if c.Color == 8 { // too few colours for smooth shading, so mix neighbours
		d := [4]float64{-6, 2, 6, -2}[y%2*2+x%2]
		col = RGB{col[0] + d, col[1] + d, col[2] + d}
	}
	p := &c.cells[y/2*c.W+x]
	if p.r != '▀' {
		*p = cell{r: '▀', fg: p.bg, bg: p.bg}
	}
	if y%2 == 0 {
		p.fg = col
	} else {
		p.bg = col
	}
}

func (c *Canvas) under(x, y int) RGB {
	if x < 0 || y < 0 || x >= c.W || y >= c.H*2 {
		return sea
	}
	p := c.cells[y/2*c.W+x]
	if p.r == '▀' && y%2 == 0 {
		return p.fg
	}
	return p.bg
}

func width(r rune) int {
	if r >= 0x1100 && (r <= 0x115f || r >= 0x2e80 && r <= 0xa4cf || r >= 0xac00 && r <= 0xd7a3 || r >= 0xf900 && r <= 0xfaff ||
		r >= 0xfe30 && r <= 0xfe6f || r >= 0xff00 && r <= 0xff60 || r >= 0xffe0 && r <= 0xffe6 || r >= 0x1f300 && r <= 0x1faff || r >= 0x20000) {
		return 2
	}
	return 1
}

func textWidth(s string) (n int) {
	for _, r := range s {
		n += width(r)
	}
	return
}

// fit cuts text to n columns, with an ellipsis if anything is missing.
func fit(s string, n int) string {
	if textWidth(s) <= n {
		return s
	}
	if n < 1 {
		return ""
	}
	var b strings.Builder
	used := 0
	for _, r := range s {
		if used+width(r) > n-1 {
			break
		}
		b.WriteRune(r)
		used += width(r)
	}
	return strings.TrimRight(b.String(), " ") + "…"
}

// text writes s at x, y, in at most n columns, and returns where it ended.
func (c *Canvas) text(x, y, n int, s string, fg RGB, bold bool) int {
	if y < 0 || y >= c.H || n <= 0 {
		return x
	}
	for _, r := range fit(s, min(n, c.W-x)) {
		if !unicode.IsPrint(r) {
			continue
		}
		w := width(r)
		if x < 0 || x+w > c.W {
			break
		}
		p := &c.cells[y*c.W+x]
		bg := p.bg
		if p.r == '▀' {
			bg = p.fg.mix(p.bg, .5)
		}
		*p = cell{r, fg, bg, bold}
		if w == 2 {
			c.cells[y*c.W+x+1] = cell{0, fg, bg, false}
		}
		x += w
	}
	return x
}

func b8(v float64) int { return int(math.Max(0, math.Min(255, v+.5))) }

func (c *Canvas) code(col RGB, ground int) string {
	r, g, b := b8(col[0]), b8(col[1]), b8(col[2])
	switch c.Color {
	case 24:
		return fmt.Sprintf("%d;2;%d;%d;%d", ground, r, g, b)
	case 8:
		return fmt.Sprintf("%d;5;%d", ground, nearest(col))
	}
	return ""
}

// nearest is the closest of the 256 colours: a 6x6x6 cube and 24 greys. Hue counts for more than
// brightness, or most of the dark ones would come out grey.
func nearest(col RGB) int {
	col = RGB{math.Round(col[0] / 4), math.Round(col[1] / 4), math.Round(col[2] / 4)}.times(4)
	if n, ok := known[col]; ok {
		return n
	}
	mean := func(c RGB) float64 { return (c[0] + c[1] + c[2]) / 3 }
	best, least := 0, math.Inf(1)
	for n, o := range palette {
		m := mean(o) - mean(col)
		d := m * m * 3
		for i := range o {
			h := o[i] - col[i] - m
			d += 2.5 * h * h
		}
		if d < least {
			best, least = n+16, d
		}
	}
	known[col] = best
	return best
}

var known = map[RGB]int{}
var palette = func() (out []RGB) {
	levels := []float64{0, 95, 135, 175, 215, 255}
	for i := 0; i < 216; i++ {
		out = append(out, RGB{levels[i/36], levels[i/6%6], levels[i%6]})
	}
	for i := 0; i < 24; i++ {
		g := float64(8 + 10*i)
		out = append(out, RGB{g, g, g})
	}
	return
}()

// render turns the grid into text, changing colour only where it changes.
func (c *Canvas) render(newline string) string {
	var out strings.Builder
	for y := 0; y < c.H; y++ {
		last := ""
		for x := 0; x < c.W; x++ {
			p := c.cells[y*c.W+x]
			if p.r == 0 {
				continue
			}
			r := p.r
			if c.Color == 0 {
				if r == '▀' {
					r = shade(p.fg.mix(p.bg, .5))
				}
				out.WriteRune(r)
				continue
			}
			weight := "22"
			if p.bold {
				weight = "1"
			}
			if now := weight + ";" + c.code(p.fg, 38) + ";" + c.code(p.bg, 48); now != last {
				out.WriteString("\x1b[" + now + "m")
				last = now
			}
			out.WriteRune(r)
		}
		if c.Color != 0 {
			out.WriteString("\x1b[0m")
		}
		if y < c.H-1 {
			out.WriteString(newline)
		}
	}
	return out.String()
}

func shade(c RGB) rune {
	light := (c[0]*.3 + c[1]*.59 + c[2]*.11) / 255
	return []rune(" .:-=+*#%")[int(math.Min(8, light*10))]
}
