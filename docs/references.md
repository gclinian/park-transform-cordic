# References

This list uses IEEE style. Every entry was checked against the document itself
or against the publisher's own bibliographic record (Crossref or the publisher
page).

Each entry is marked with one of two labels:

- **[read in full]**: the full text was read.
- **[abstract only]**: only the abstract and the bibliographic record were read.
  Cite an abstract-only source for nothing beyond its abstract.

References [1]–[3] are the architecture sources named in `SPEC.md`. Material
that could not be confirmed is listed in `related_work_unverified.md`.

## Architecture sources named in the brief

[1] Microsemi Corporation, "Microsemi Motor Control Solutions," White Paper,
doc. no. 55900182-1/06.14, Aliso Viejo, CA, USA, Jun. 2014. [Online].
Available:
https://ww1.microchip.com/downloads/aemdocuments/documents/fpga/ProductDocuments/SupportingCollateral/motor_control_solutions_wp.pdf
**[read in full]**

[2] Xilinx, Inc., *CORDIC v6.0 LogiCORE IP Product Guide*, PG105 (Vivado Design
Suite), Aug. 6, 2021. [Online]. Available:
https://www.amd.com/content/dam/xilinx/support/documents/ip_documentation/cordic/v6_0/pg105-cordic.pdf
**[read in full]**

[3] R. Andraka, "A survey of CORDIC algorithms for FPGA based computers," in
*Proc. 1998 ACM/SIGDA 6th Int. Symp. Field Programmable Gate Arrays (FPGA '98)*,
Monterey, CA, USA, Feb. 1998, pp. 191–200, doi: 10.1145/275107.275139.
**[read in full]** We read the author's copy
(http://www.andraka.com/files/crdcsrvy.pdf). Its page locators are author-copy
pages; see `related_work.md`.

[4] AMD (Xilinx), "Performance and Resource Utilization for CORDIC v6.0," Vivado
Design Suite Release 2026.2. [Online]. Available:
https://download.amd.com/docnav/documents/ip_attachments/cordic.html (accessed
Nov. 30, 2026). This page is the target of the PG105 p. 9 resource link.
**[read in full]**

## CORDIC theory and error analysis

[5] J. E. Volder, "The CORDIC trigonometric computing technique," *IRE Trans.
Electron. Comput.*, vol. EC-8, no. 3, pp. 330–334, Sep. 1959,
doi: 10.1109/TEC.1959.5222693. **[abstract only]**

[6] J. S. Walther, "A unified algorithm for elementary functions," in *Proc.
Spring Joint Computer Conf. (AFIPS '71 Spring)*, Atlantic City, NJ, USA,
May 1971, p. 379, doi: 10.1145/1478786.1478840. The publisher record gives the
first page only; the last page is unverified. **[abstract only]**

[7] Y. H. Hu, "The quantization effects of the CORDIC algorithm," *IEEE Trans.
Signal Process.*, vol. 40, no. 4, pp. 834–844, Apr. 1992,
doi: 10.1109/78.127956. **[abstract only]** Its convergence conditions are cited
as reported in [10].

[8] Y. H. Hu, "CORDIC-based VLSI architectures for digital signal processing,"
*IEEE Signal Process. Mag.*, vol. 9, no. 3, pp. 16–35, Jul. 1992,
doi: 10.1109/79.143467. **[abstract only]**

[9] P. K. Meher, J. Valls, T.-B. Juang, K. Sridharan, and K. Maharatna, "50 years
of CORDIC: Algorithms, architectures, and applications," *IEEE Trans. Circuits
Syst. I, Reg. Papers*, vol. 56, no. 9, pp. 1893–1907, Sep. 2009,
doi: 10.1109/TCSI.2009.2025803. **[abstract only]**

[10] J. Vankka, "Direct digital synthesizers: Theory, design and applications,"
D.Sc. (Tech.) dissertation, Dept. Elect. Commun. Eng., Electronic Circuit Design
Lab., Helsinki Univ. Technol., Nov. 2000, ISBN 951-22-5232-5. [Online].
Available:
https://aaltodoc.aalto.fi/server/api/core/bitstreams/82529cd1-8a15-4773-bbc3-18a27ce66376/content
**[read in full]** We used Chapter 4.

[11] Y.-M. Kim, "Error analysis of CORDIC processor with FPGA implementation,"
arXiv:2308.01025v1 [eess.SY], Aug. 2023. [Online]. Available:
https://arxiv.org/abs/2308.01025 **[read in full]** This is a preprint.

## Course textbook

[12] K. K. Parhi, *VLSI Digital Signal Processing Systems: Design and
Implementation*. New York, NY, USA: Wiley, 1999, ISBN 978-0-471-24186-7.
[Online]. Available:
https://www.wiley.com/en-us/VLSI+Digital+Signal+Processing+Systems%3A+Design+and+Implementation-p-9780471241867
**[abstract only]** Only the publisher's description and table of contents were
read. We cite chapters by title.

## Published implementations

[13] Microchip Technology Inc., "FOC Transformations" (v4.2), Sec. 4 in *Motor
Control Solutions IP Core Bundle*, Online Reference, Rev. A. [Online].
Available:
https://onlinedocs.microchip.com/oxy/GUID-1FA71EFE-E674-4DB4-9F98-1C11A2BB7F80-en-US-1/GUID-72E3E305-00C0-4BD3-A70B-70D6079F61CD.html
**[read in full]** We read the Introduction, Table 4-1 and Secs. 4.1–4.4.

[14] AMD (Xilinx), "Sensor based field-orientated control (FOC)," Vitis Libraries,
Motor Control Library (L1), benchmark page (Table 3) and L1 IP guide (Table 1),
with the HLS sources in motor_control/L1, main branch. [Online]. Available:
https://github.com/Xilinx/Vitis_Libraries/blob/main/motor_control/docs/src/benchmark/FOC_sensor.rst
(accessed Nov. 30, 2026). **[read in full]**

[15] Intel, "AN 669: Drive-On-Chip Design Example for Cyclone V Devices," doc.
683466, ed. 2022-05-15, Sec. 9.9. [Online]. Available:
https://docs.altera.com/r/docs/683466/current/an-669-drive-on-chip-design-example-for-cyclone-v-devices/dsp-builder-for-intel-fpgas-model-resource-usage?contentId=It1aQT5Yp7XyNgBsfPoFPA
**[read in full]** We read Secs. 9.9, 9.9.1, 9.9.4 and 9.9.5.

[16] A. Milik and T. Rudnicki, "A mixed hardware-software implementation of a
high-performance PMSM controller," *Electronics*, vol. 12, no. 2, Art. no. 440,
Jan. 2023, doi: 10.3390/electronics12020440. **[read in full]**

[17] G. Góra, M. Petko, K. Gac, J. Górski, J. Iwaniec, M. Mańka, and
W. Zabierowski, "The impact of computational accuracy on the quality of direct
drive control," *Electronics*, vol. 13, no. 6, Art. no. 1052, Mar. 2024,
doi: 10.3390/electronics13061052. **[read in full]**

[18] G. Góra, G. Karpiel, P. Mars, R. Sitek, and M. Goczał, "Sprzętowa
implementacja transformacji Clarka i Parka [Hardware implementation of the
Clarke and Park transformations]," *Maszyny Elektryczne – Zeszyty Problemowe*,
no. 1/2017 (113), pp. 23–29, 2017 (in Polish). [Online]. Available:
https://yadda.icm.edu.pl/baztech/element/bwmeta1.element.baztech-800a9577-0dfd-469d-8cb3-6027b95c2048/c/Karpiel_Sprzetowa_Maszyny_Elektryczne_nr_1_2017.pdf
**[read in full]**

[19] A. S. N. Mokhtar, M. B. I. Reaz, M. Marufuzzaman, and M. A. M. Ali,
"Hardware implementation of a high speed inverse Park transformation using
CORDIC and PLL for FOC brushless servo drive," *Elektronika ir Elektrotechnika*,
vol. 19, no. 3, pp. 23–26, 2013, doi: 10.5755/j01.eee.19.3.1267.
**[read in full]** The PDF byline prints "Raez"; the journal and Crossref give
"Reaz".

[20] N. D. Le, L. Q. Linh, N. T. H. Cong, P. Vu, and T. L. Nguyen,
"Field-programmable gate array-based field-oriented control for permanent
magnet synchronous motor drive," *TELKOMNIKA Telecommun. Comput. Electron.
Control*, vol. 21, no. 2, pp. 448–458, Apr. 2023,
doi: 10.12928/TELKOMNIKA.v21i2.23560. **[read in full]**

[21] U. Vishnoi and T. G. Noll, "Area- and energy-efficient CORDIC accelerators
in deep sub-micron CMOS technologies," *Adv. Radio Sci.*, vol. 10, pp. 207–213,
2012, doi: 10.5194/ars-10-207-2012. **[read in full]**
