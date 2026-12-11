# Build the librocade examples with LuaLaTeX, using the package files of
# the folder above.
#
#   make                  every example as PDF (with the files it exports)
#   make NAME.pdf         one example, e.g. make librocade-heritage.pdf
#   make png              every example as a PNG for sharing (needs Poppler;
#                         the first page of a longer example)
#   make NAME.png         one PNG, e.g. make librocade-kids-belt.png
#   make clean            remove the LaTeX build files
#   make distclean        remove everything rendered as well
#
# Rendered files are not tracked in git (see ../.gitignore).

SOURCES  := $(wildcard librocade-*.tex)
PDFS     := $(SOURCES:.tex=.pdf)
PNGS     := $(SOURCES:.tex=.png)
PACKAGE  := $(wildcard ../librocade.sty ../librocade.lua ../librocadelibrary*.code.tex)

LUALATEX := lualatex -interaction=nonstopmode -halt-on-error
PNGSIZE  := 3000
export TEXINPUTS := ..:$(TEXINPUTS)

.PHONY: all png clean distclean

all: $(PDFS)

png: $(PNGS)

%.pdf: %.tex $(PACKAGE)
	$(LUALATEX) $<

# the belts are long and thin: more pixels along their length
librocade-kids-belt.png librocade-kids-belt-candy.png: PNGSIZE := 4000

%.png: %.pdf
	pdftoppm -png -scale-to $(PNGSIZE) -singlefile $< $*

clean:
	rm -f *.aux *.log *.out *.nav *.snm *.toc *.vrb *.fls *.fdb_latexmk

# librocade-design.json is a source (a design from the mini program) and stays
distclean: clean
	rm -f *.pdf *.png *.svg *.wif *.txt *.csv
	rm -f $(filter-out librocade-design.json,$(wildcard *.json))
