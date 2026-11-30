# Searched for but not confirmed: do not cite

This file lists everything we looked for during the related-work search but
could not confirm from a primary document or from the publisher's own
bibliographic record. Nothing here may appear in the report or the slides as a
fact or a citation. To use an item, first obtain the primary document, check
the item against it, and then move it into `related_work.md` and
`references.md` with a locator.

Reference numbers `[n]` refer to `references.md`.

## Brief sources

### Microsemi white paper [1]

- **How sin/cos reach the Park and Inverse Park blocks.** Figure 1 draws the
  "Sine/Cosine Lookup Memory" unconnected (θ in, "Value" out), and the text
  adds nothing.
- **Organisation of the lookup memory.** The white paper does not state the
  depth, word width, quarter- or full-wave layout, interpolation, block RAM or
  logic implementation, or the number of reads per cycle.
- **Cost and timing of the FOC design.** No resource utilisation (LE, FF, RAM,
  DSP) and no Fmax are given for the FOC design, the Park blocks or the lookup
  memory. The paper gives only the device capacity, the loop time of about
  6 µs and the 50 µs six-axis window. The clock frequency is not stated.
- **Hardware sharing between Park and Inverse Park.** Whether the two share
  hardware is not stated; they are drawn as separate blocks.
- **Circled numbers 1–9 in Figure 1.** The text never explains them. Reading
  them as an execution order is an interpretation.

### Xilinx PG105 [2]

- **Undocumented internals.** The guide does not say how coarse rotation is
  implemented, or whether internal micro-rotation shifts are rounded or
  truncated.
- **Latency of a specific configuration.** Only the basic statement "N cycles"
  is given, where N is the output width. The actual value is deferred to the
  Vivado IDE.
- **Compensation-scaling default for Rotate.** p. 19 says compensation is
  selected by default; Table 4-2 (p. 43) says No_Scale_Compensation.
- **Intended sign convention.** Eq. 3-2c and Eq. 3-3c conflict as printed. Eq.
  3-2a/b with the stated α selection rule rotate by −θ, whereas Eq. 3-1 rotates
  by +θ.
- **Index range.** The micro-rotations start at i = 0, but the scale-factor
  product starts at i = 1 (Eqs. 3-6, 3-7).

### Andraka [3]

- **Proceedings page numbers for individual statements.** Only the range
  191–200 is confirmed. The rule "author-copy page k = proceedings page 190 + k"
  is plausible but unverified.
- **Author copy versus published version.** That the author's copy is identical
  to the ACM version is unconfirmed; the ACM Digital Library page returned
  HTTP 403.
- **Identity of the two promised designs.** It is our reading, not the text,
  that the "minimum hardware solution" and "maximum performance solution"
  promised in Sec. 4 are the bit-serial and the unrolled/pipelined designs.

### AMD resource page [4]

- **No vendor figures at our word lengths or pipelining.** The page has no
  Sin_and_Cos row at 16 or 18 bits and no Maximum-pipelining row of any kind.
- **Values may change.** The page is a live Vivado 2026.2 table. Its values may
  differ from those current when PG105 (2021) was issued.

## CORDIC theory and error analysis

### Hu 1992, IEEE TSP [7]

- **Hu's own analysis.** The full text was not read, so none of the following
  is confirmed:
  - his symbols, equation numbers and explicit bounds for approximation error
    and rounding error;
  - his treatment of scaling error, his expression for the overall error and
    his simulation examples;
  - whether he bounds each component or the vector norm;
  - whether he assumes truncation or rounding.
- **What was seen.** The only Hu-attributed formula seen is
  |z_n| ≤ atan(2^−(n−1)), and it was seen in Vankka [10], p. 27, not in Hu.
- **Abstract wording.** It was checked against the OpenAlex index only, not
  against IEEE Xplore.

### Hu 1988, ICASSP-88 conference version

Y. H. Hu, "The quantization effects of the CORDIC algorithm (coordinate rotation
digital computer)," ICASSP-88, New York, pp. 1822–1825,
doi: 10.1109/ICASSP.1988.196976.

- **Status.** Only the bibliographic record was seen. The year comes from the
  container title, because the record's issued date is empty.
- **Content.** Not read.

### Kota and Cavallaro 1993

K. Kota and J. R. Cavallaro, "Numerical accuracy and hardware tradeoffs for
CORDIC arithmetic for special-purpose processors," IEEE Trans. Computers,
vol. 42, no. 7, pp. 769–779, July 1993, doi: 10.1109/12.237718.

- **Status.** The bibliographic record and Vankka's bibliography entry were
  verified.
- **Content.** Not read. The only statement about it comes from Vankka [10]
  (p. 26): its approximation-error analysis includes arctangent quantisation.
  Cite it only as "as reported in [10]", if at all.

### Hu 1992, IEEE Signal Processing Magazine [8]

- **Architecture content.** The full text was not read. Its content on
  processor arrays, pipelining, latency and cost is unverified.

### Meher et al. 2009 [9]

- **Taxonomy and scale-factor methods.** The paper's taxonomy of iterative,
  pipelined and unfolded (parallel) CORDIC architectures, and its scale-factor
  compensation methods, are unverified.
- **Why they could not be read.** The accepted manuscript at eprints.soton.ac.uk
  returned HTTP 401/403, and a second postprint host did not resolve.

### Walther 1971 [6]

- **Last page.** The range 379–385 appears only in secondary reference lists.
  The publisher record gives page 379 only.
- **Content.** His equations, convergence-domain values and hardware figures
  were not read.
- **Unofficial scan.** One was found on a document-sharing site but not
  fetched. Do not use it.

### Volder 1959 [5]

- **Content beyond the abstract.** The iteration equations, the numerical value
  of K, the convergence range and the hardware details were not read.

### Abstract wording for [5]–[9]

- **Source of the wording.** For all five papers the abstract text comes from
  the OpenAlex index. The IEEE Xplore and ACM Digital Library landing pages
  could not be loaded for a word-for-word comparison.

### Vankka 2000 [10]

- **Eq. (4.32).** The claim that the term (4.31) "is very close to 1.1792 n" does
  not reproduce: the printed expression evaluates to n + 3.180. Do not use
  (4.32).
- **Table 4.1.** It could not be reproduced exactly from (4.30) with δ² = 1/3:
  the result is about 2 % lower (2.312e−6 against 2.3601e−6 at n = 10). The δ²
  that the thesis actually used is unknown, so quote the table only as printed.

### Kim 2023 [11]

- **790 LUT / 851 FF.** Whether these counts are post-synthesis or
  post-implementation is not stated; the figure caption says "Synthesis
  picture".
- **The 4.337 ns slack.** The clock constraint behind it is not stated. The
  "230.57 MHz" is the reciprocal of a slack and is not a valid Fmax.
- **Part number.** The exact ZedBoard part number is not stated.
- **Formulas outside eqs. (16)–(17) and (23)–(25).** These should not be relied
  on. Eq. (1) defines the incremental angle as 2^−i, and the MSE eq. (28)
  contains a questionable running product.

## Textbook

### Parhi [12]

- **Chapter numbers.** The numbers (for example Folding = 6, Unfolding = 5)
  come only from list order on the publisher's table of contents. No opened
  page prints them.
- **Section contents.** We did not see them. In particular, we do not know
  whether CORDIC or digit-serial arithmetic appears inside "Bit-Level
  Arithmetic Architectures", or how cut-set pipelining, unfolding or folding
  are defined in the book.
- **Second edition.** A second edition (ISBN 978-1-118-12853-4), reportedly
  with a CORDIC chapter, was not checked.

## Implementations

### AMD Vitis FOC [14]

- **Target part behind the 23.2 figures.** It cannot be determined. The
  benchmark page builds for xc7z010-clg400-1; description.json allowlists
  xck26-sfvc784-2LV-c.
- **A 2023.1 "Profiling" page on docs.amd.com.** It was seen only in a search
  summary.
- **The release-notes claim** that from 2024.2 IP_FOC became a register
  container of 12 fine-grained APIs. Not opened.

### Microchip FOC Transformations v4.2 [13]

- **Latency.** The latency from start to park_done is not in the pages read,
  and the timing diagram (Figure 4-4) was not inspected for cycle annotations.
- **sin/cos method.** The internal method for generating sin/cos is not
  documented in the pages read.

### Intel AN 669 [15]

- **Unstated conditions.** Section 9.9.5 does not state the Cyclone V part
  number, the Quartus/DSP Builder version, the clock or the folding factor of
  each row.
- **Cycle conversions.** Any conversion from latency to cycles assumes the
  Table 18 default of 100 MHz.

### Milik and Rudnicki 2023 [16]

These internal inconsistencies are unresolved in the paper:

- the LUT sin/cos is "6 clock cycles" in the text but tC = 30 ns (3 cycles) in
  Table 2;
- S2R is "12 clock cycles" on p. 6 but 14 cycles / 140 ns on p. 16 and in
  Table 2;
- S2R is 145 LUT / 266.5 MHz in Table 2 but 144 LUT / 275.5 MHz in Table 3.

### Góra et al. 2017 [18] and 2024 [17]

- **CORDIC structure.** Neither paper says whether its CORDIC component is
  iterative or unrolled.
- **"Not pipelined".** An earlier draft claimed that the 2017 module "is not
  pipelined". That statement is not in the paper.
- **The 0.707 / 0.598 LSB figures** are labelled mean-square error in the 2017
  paper, not RMS error.

### Mokhtar et al. 2013 [19]

- **Device.** The FPGA device is not named.
- **Latency clock.** It is unclear whether the 4-cycle latency is at the 24 MHz
  input clock or the 144 MHz PLL clock.
- **Table I.** The paper's second-hand figures were not checked against their
  primary sources. Do not cite any of them:
  - Kung et al., 25 MHz, 0.2 µs, 5 cycles, 24,576 memory bits;
  - de Castro et al., 78 MHz, 30 cycles;
  - Infineon, 40 MHz, 775 ns, 31 cycles;
  - Freescale, 45 cycles;
  - Texas Instruments, 20 MHz, 5.05 / 6.03 µs, 101 / 126 cycles;
  - Rachid et al., 100 MHz and 8 MHz, 6 cycles.

### Le et al. 2023 [20]

- **Clock and word lengths.** Neither is stated.
- **BRAM utilisation.** It is printed as 47.6 % for 1 of 60 blocks.

### Sources found but not opened (no content or numbers verified)

- **Tufekci, Onal, Dere and Ugurdag**, "Efficient FPGA implementation of field
  oriented control for 3-phase machine drives," IEEE EWDTS 2020,
  doi: 10.1109/EWDTS50664.2020.9224884.
- **Microchip CoreCORDIC handbook.** It reportedly has word-serial, parallel and
  bit-serial resource tables.
- **Microsemi, "Park and Inverse Park Transformations Hardware Implementation
  User Guide" (2013).** Góra et al. [18] cite a 2013 Microsemi user guide on an
  MSS software implementation, which may be a different document.
- **Intel AN 773 (MAX 10 Drive-On-Chip, document 683072)** and the other
  Drive-On-Chip resource tables. Figures seen only in search snippets, such as
  "MAX 10 20,010 LEs / 53 multipliers", are not verified.

### No ASIC Park-transform or FOC data found

No standard-cell implementation of a Park transform or FOC current loop that
reports area or gate count was found and opened. The only ASIC point is the
generic CORDIC macro of Vishnoi and Noll [21], which is custom-cell layout, not
standard-cell synthesis.
