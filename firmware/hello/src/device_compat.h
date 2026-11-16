/* Copyright (c) 2026 Clifford Swartz. MIT.
 * Equivalent DFP spellings used by the shared peripheral self-tests.
 * These select the same reference/input or first register, without changing
 * test values, tolerances, stimuli or pass/fail logic.
 */
#ifndef PP_DEVICE_COMPAT_H
#define PP_DEVICE_COMPAT_H

#ifndef PP_TC0_HANDLER
#define PP_TC0_HANDLER TC0_Handler
#endif

/* PIC32CM-JH_DFP calls the analog supply AVDD; MC_DFP calls it VDDANA. */
#if !defined(ADC_INPUTCTRL_MUXPOS_SCALEDVDDANA) && defined(ADC_INPUTCTRL_MUXPOS_SCALEDAVDD)
#define ADC_INPUTCTRL_MUXPOS_SCALEDVDDANA ADC_INPUTCTRL_MUXPOS_SCALEDAVDD
#endif
#if !defined(DAC_CTRLB_REFSEL_VDDANA) && defined(DAC_CTRLB_REFSEL_AVDD)
#define DAC_CTRLB_REFSEL_VDDANA DAC_CTRLB_REFSEL_AVDD
#endif

/* First compare/alarm register, across RTC U2250 and RTC 03608 headers. */
#if defined(RTC_MODE0_COMP0_Msk)
#define PP_RTC_COMP0(mode) ((mode).RTC_COMP0)
#else
#define PP_RTC_COMP0(mode) ((mode).RTC_COMP)
#endif
#if defined(RTC_MODE2_MASK0_SEL)
#define PP_RTC_ALARM0(mode) ((mode).RTC_ALARM0)
#define PP_RTC_MASK0(mode) ((mode).RTC_MASK0)
#define PP_RTC_MASK_SEL(value) RTC_MODE2_MASK0_SEL(value)
#else
#define PP_RTC_ALARM0(mode) ((mode).RTC_ALARM)
#define PP_RTC_MASK0(mode) ((mode).RTC_MASK)
#define PP_RTC_MASK_SEL(value) RTC_MODE2_MASK_SEL(value)
#endif

/* Both U2223 headers place the priority control at 0x14, mask 0x8F8F8F8F. */
#if defined(DMAC_PRICTRL0_Msk)
#define PP_DMAC_PRICTRL(dmac) ((dmac)->DMAC_PRICTRL0)
#else
#define PP_DMAC_PRICTRL(dmac) ((dmac)->DMAC_PRICTRL)
#endif
#endif
