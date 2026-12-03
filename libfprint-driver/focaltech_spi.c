/*
 * FocalTech FT9362 (ACPI FTE3600) SPI fingerprint sensor driver for libfprint
 *
 * The register protocol was derived from observing the behaviour of the
 * vendor's Windows driver; see the AGENTS.md of the fte3600-fingerprint-linux
 * project for the full protocol notes.
 *
 * The sensor is a small (64x80, 12 bit) press sensor. NBIS cannot find enough
 * minutiae on such small images, so this driver performs host-side matching
 * with SIFT keypoints (focaltech_spi_sift.cpp) and stores the features of
 * every enrollment touch in the print (FPI_PRINT_RAW).
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 */

#define FP_COMPONENT "focaltech_spi"

#include "drivers_api.h"
#include "focaltech_spi_sift.h"

#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <linux/spi/spidev.h>
#include <math.h>
#include <string.h>

#define FT_W                    64
#define FT_H                    80
#define FT_PIX                  (FT_W * FT_H)
#define FT_CHIP_ID              0x9362
#define FT_ENROLL_STAGES        30
#define FT_POLL_MS              40
#define FT_SETTLE_MS            150
#define FT_SETTLE_MAX_MS        1000
#define FT_COVER_BLOCK_MEAN     120
#define FT_COVER_GOOD           0.85
#define FT_COVER_MIN            0.70
#define FT_MIN_KEYPOINTS        25
#define FT_DEFAULT_THRESHOLD    10   /* best template score */
#define FT_DEFAULT_THRESHOLD2   6    /* second best: a genuine finger matches several templates */
#define FT_DEFAULT_THRESHOLD_SOLO 12 /* a single template this strong is enough on its own */
#define FT_DAC_START            57
#define FT_DAC_TARGET           2350
#define FT_PRINT_VERSION        1
#define FT_SPI_SPEED_HZ         4000000

/* finger presence: mean and contrast of (base - frame) */
#define FT_FINGER_MEAN          150
#define FT_FINGER_SD            120
#define FT_EMPTY_MEAN           60
#define FT_STALE_BASE_MEAN      (-150)

struct _FpiDeviceFocaltechSpi
{
  FpDevice   parent;

  int        spi_fd;
  int        img_dac;
  int        threshold;
  int        threshold2;
  int        threshold_solo;
  guint16    base[FT_PIX];
  guint16    frame[FT_PIX];

  /* state of the running action */
  GSource   *poll_source;
  gboolean   wait_lift;
  gboolean   settling;
  gint64     settle_start;
  double     best_cov;
  guint16    best[FT_PIX];
  int        stage;
  GPtrArray *enroll_feats;   /* FtsFeatures* */
};

G_DECLARE_FINAL_TYPE (FpiDeviceFocaltechSpi, fpi_device_focaltech_spi, FPI,
                      DEVICE_FOCALTECH_SPI, FpDevice);
G_DEFINE_TYPE (FpiDeviceFocaltechSpi, fpi_device_focaltech_spi, FP_TYPE_DEVICE);

static const FpIdEntry id_table[] = {
  { .udev_types = FPI_DEVICE_UDEV_SUBTYPE_SPIDEV, .spi_acpi_id = "FTE3600" },
  { .udev_types = 0 }
};

/* ------------------------------------------------------------------ SPI */

/*
 * One full-duplex transfer with chip select held: the command bytes are
 * clocked out first and the answer is clocked in right after them, in the
 * same transfer. (A write transfer followed by a read transfer, as
 * FpiSpiTransfer does, is not accepted by this chip.)
 */
static gboolean
ft_xfer (FpiDeviceFocaltechSpi *self,
         const guint8 *wr, gsize wlen,
         guint8 *rd, gsize rlen,
         GError **error)
{
  gsize n = wlen + rlen;
  g_autofree guint8 *tx = g_malloc0 (n);
  g_autofree guint8 *rx = g_malloc0 (n);
  struct spi_ioc_transfer xfer = { 0 };

  memcpy (tx, wr, wlen);
  xfer.tx_buf = (gsize) tx;
  xfer.rx_buf = (gsize) rx;
  xfer.len = n;
  xfer.speed_hz = FT_SPI_SPEED_HZ;
  xfer.bits_per_word = 8;

  if (ioctl (self->spi_fd, SPI_IOC_MESSAGE (1), &xfer) < 0)
    {
      g_set_error (error, G_IO_ERROR, g_io_error_from_errno (errno),
                   "SPI transfer of %" G_GSIZE_FORMAT " bytes failed: %s", n, g_strerror (errno));
      return FALSE;
    }
  if (rlen)
    memcpy (rd, rx + wlen, rlen);
  return TRUE;
}

static gboolean
ft_spi_setup (FpiDeviceFocaltechSpi *self, GError **error)
{
  guint8 mode = SPI_MODE_0, bits = 8;
  guint32 speed = FT_SPI_SPEED_HZ;
  g_autofree char *bufsiz = NULL;

  if (ioctl (self->spi_fd, SPI_IOC_WR_MODE, &mode) < 0 ||
      ioctl (self->spi_fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0 ||
      ioctl (self->spi_fd, SPI_IOC_WR_MAX_SPEED_HZ, &speed) < 0)
    {
      g_set_error (error, G_IO_ERROR, g_io_error_from_errno (errno),
                   "cannot configure spidev: %s", g_strerror (errno));
      return FALSE;
    }
  /* an image is read in a single 10 KB transfer */
  if (g_file_get_contents ("/sys/module/spidev/parameters/bufsiz", &bufsiz, NULL, NULL) &&
      g_ascii_strtoull (bufsiz, NULL, 10) < FT_PIX * 2 + 64)
    {
      g_set_error (error, FP_DEVICE_ERROR, FP_DEVICE_ERROR_GENERAL,
                   "spidev bufsiz is too small (%s); load spidev with bufsiz=65536",
                   g_strstrip (bufsiz));
      return FALSE;
    }
  return TRUE;
}

static gboolean
ft_cmd (FpiDeviceFocaltechSpi *self, guint8 a, guint8 b, GError **error)
{
  const guint8 wr[3] = { a, b, 0 };

  return ft_xfer (self, wr, 3, NULL, 0, error);
}

static gboolean
ft_sfr_w (FpiDeviceFocaltechSpi *self, guint8 reg, guint8 val, GError **error)
{
  const guint8 wr[4] = { 0x09, 0xF6, reg, val };

  return ft_xfer (self, wr, 4, NULL, 0, error);
}

static gboolean
ft_sfr_r (FpiDeviceFocaltechSpi *self, guint8 reg, guint8 *val, GError **error)
{
  const guint8 wr[4] = { 0x08, 0xF7, reg, 0 };

  return ft_xfer (self, wr, 4, val, 1, error);
}

static gboolean
ft_r16 (FpiDeviceFocaltechSpi *self, guint16 addr, guint16 *val, GError **error)
{
  const guint8 wr[6] = { 0x04, 0xFB, addr >> 8, addr & 0xFF, 0, 1 };
  guint8 rd[6];

  if (!ft_xfer (self, wr, 6, rd, 6, error))
    return FALSE;
  *val = (rd[0] << 8) | rd[1];
  return TRUE;
}

static gboolean
ft_w16 (FpiDeviceFocaltechSpi *self, guint16 addr, guint16 val, GError **error)
{
  const guint8 wr[8] = { 0x05, 0xFA, addr >> 8, addr & 0xFF, 0, 1, val >> 8, val & 0xFF };

  return ft_xfer (self, wr, 8, NULL, 0, error);
}

static gboolean
ft_rmw (FpiDeviceFocaltechSpi *self, guint16 addr, guint16 and_mask, guint16 or_bits, GError **error)
{
  guint16 v;

  if (!ft_r16 (self, addr, &v, error))
    return FALSE;
  return ft_w16 (self, addr, (v & and_mask) | or_bits, error);
}

/* ------------------------------------------------------------------ chip */

#define TRY(x) G_STMT_START { if (!(x)) return FALSE; } G_STMT_END

static gboolean
ft_config_spi_mode (FpiDeviceFocaltechSpi *self, GError **error)
{
  guint8 v = 0;

  for (int i = 0; i < 30; i++)
    {
      TRY (ft_sfr_w (self, 0xC6, 1, error));
      g_usleep (4000);
      TRY (ft_sfr_r (self, 0xC6, &v, error));
      if (v == 1)
        return TRUE;
    }
  g_set_error (error, FP_DEVICE_ERROR, FP_DEVICE_ERROR_PROTO, "sensor did not accept SPI mode");
  return FALSE;
}

static gboolean
ft_wakeup (FpiDeviceFocaltechSpi *self, GError **error)
{
  guint8 st = 0;

  TRY (ft_cmd (self, 0x5A, 0xA5, error));
  TRY (ft_sfr_r (self, 0x80, &st, error));
  if (st != 0x50)
    TRY (ft_cmd (self, 0xC0, 0x3F, error));   /* back to idle */
  return ft_cmd (self, 0xA5, 0x5A, error);
}

static gboolean
ft_img_mode_init (FpiDeviceFocaltechSpi *self, int dac, GError **error)
{
  TRY (ft_wakeup (self, error));
  TRY (ft_w16 (self, 0x9801, 0xFC80 | dac, error));
  TRY (ft_w16 (self, 0x9800, 0x4FFE, error));
  TRY (ft_w16 (self, 0x9804, 0x27CA, error));
  /* scan rate 2M */
  TRY (ft_rmw (self, 0x9806, 0x00FF, 0x0400, error));
  TRY (ft_w16 (self, 0x980A, 0x0483, error));
  TRY (ft_w16 (self, 0x980B, 0x0208, error));
  TRY (ft_w16 (self, 0x9807, 0x18E1, error));
  TRY (ft_w16 (self, 0x9887, 0x0002, error));
  TRY (ft_w16 (self, 0x9805, 0x0000, error));
  TRY (ft_w16 (self, 0x9811, 0x01FE, error));
  TRY (ft_rmw (self, 0x9A83, 0xFFFF, 0x0020, error));
  TRY (ft_rmw (self, 0x9A83, 0xFFFF, 0x0040, error));
  /* "power on or ESD revert initial" */
  TRY (ft_sfr_w (self, 0x8E, 0xF4, error));
  TRY (ft_sfr_w (self, 0x90, 0x00, error));
  TRY (ft_sfr_w (self, 0x91, 0x07, error));
  TRY (ft_sfr_w (self, 0x92, 0xD0, error));
  return ft_sfr_w (self, 0x90, 0x01, error);
}

static gboolean
ft_scan (FpiDeviceFocaltechSpi *self, int dac, guint16 *out, GError **error)
{
  static const guint8 rd_img[6] = { 0x06, 0xF9, 0x9A, 0x05, FT_PIX >> 8, FT_PIX & 0xFF };
  g_autofree guint8 *buf = g_malloc (FT_PIX * 2);
  guint8 st;

  TRY (ft_img_mode_init (self, dac, error));
  TRY (ft_cmd (self, 0xC4, 0x3B, error));          /* image mode */
  TRY (ft_sfr_r (self, 0x80, &st, error));
  TRY (ft_rmw (self, 0x9800, 0xFFFF, 0x0001, error));  /* start scan */
  TRY (ft_xfer (self, rd_img, sizeof (rd_img), buf, FT_PIX * 2, error));
  TRY (ft_w16 (self, 0x9A84, 0x0020, error));      /* scan end: clear flag */
  for (int i = 0; i < FT_PIX; i++)
    out[i] = (buf[2 * i] << 8) | buf[2 * i + 1];
  return TRUE;
}

static double
ft_center_mean (const guint16 *img)
{
  double sum = 0;
  int n = 0;

  for (int y = 10; y < FT_H - 10; y++)
    for (int x = 8; x < FT_W - 8; x++, n++)
      sum += img[y * FT_W + x];
  return sum / n;
}

static void
ft_finger_score (FpiDeviceFocaltechSpi *self, double *mean, double *sd)
{
  double s = 0, s2 = 0;
  int n = 0;

  for (int y = 2; y < FT_H - 2; y++)
    for (int x = 3; x < FT_W - 3; x++, n++)
      {
        double d = (double) self->base[y * FT_W + x] - self->frame[y * FT_W + x];
        s += d;
        s2 += d * d;
      }
  *mean = s / n;
  *sd = sqrt (MAX (s2 / n - (*mean) * (*mean), 0));
}

static gboolean
ft_calibrate (FpiDeviceFocaltechSpi *self, GError **error)
{
  int dac = FT_DAC_START, best_dac = FT_DAC_START;
  double best_err = G_MAXDOUBLE;
  gboolean tried[256] = { FALSE };
  guint32 acc[FT_PIX] = { 0 };

  for (int i = 0; i < 12; i++)
    {
      double m, err;

      TRY (ft_scan (self, dac, self->frame, error));
      m = ft_center_mean (self->frame);
      err = fabs (m - FT_DAC_TARGET);
      tried[dac] = TRUE;
      fp_dbg ("calibration: DAC %d -> mean %.1f", dac, m);
      if (err < best_err)
        best_err = err, best_dac = dac;
      if (err < 250)
        break;
      dac += (m < FT_DAC_TARGET) ? 1 : -1;
      if (dac < 20 || dac > 120 || tried[dac])
        break;
    }
  self->img_dac = best_dac;

  for (int k = 0; k < 4; k++)
    {
      TRY (ft_scan (self, self->img_dac, self->frame, error));
      for (int i = 0; i < FT_PIX; i++)
        acc[i] += self->frame[i];
    }
  for (int i = 0; i < FT_PIX; i++)
    self->base[i] = acc[i] / 4;
  fp_info ("calibrated: image DAC %d", self->img_dac);
  return TRUE;
}

static gboolean
ft_chip_init (FpiDeviceFocaltechSpi *self, GError **error)
{
  guint16 id;

  TRY (ft_config_spi_mode (self, error));
  TRY (ft_config_spi_mode (self, error));
  TRY (ft_r16 (self, 0x9A8B, &id, error));
  if (id != FT_CHIP_ID)
    {
      g_set_error (error, FP_DEVICE_ERROR, FP_DEVICE_ERROR_NOT_SUPPORTED,
                   "unexpected chip id 0x%04x", id);
      return FALSE;
    }
  fp_info ("FocalTech FT9362 detected (chip id 0x%04x)", id);
  TRY (ft_w16 (self, 0x9A84, 0xFFFF, error));   /* clear interrupt flags */
  TRY (ft_wakeup (self, error));
  return ft_calibrate (self, error);
}

static void
ft_idle (FpiDeviceFocaltechSpi *self)
{
  g_autoptr(GError) error = NULL;

  if (!ft_wakeup (self, &error) || !ft_cmd (self, 0xC0, 0x3F, &error))
    fp_warn ("could not put sensor to idle: %s", error->message);
}

/* ------------------------------------------------------------------ prints */

static GVariant *
ft_feats_to_variant (GPtrArray *feats)
{
  gsize total = 0, off = 0;
  g_autofree guint8 *blob = NULL;

  for (guint i = 0; i < feats->len; i++)
    total += fts_serialized_size (g_ptr_array_index (feats, i));
  blob = g_malloc (MAX (total, 1));
  for (guint i = 0; i < feats->len; i++)
    {
      FtsFeatures *f = g_ptr_array_index (feats, i);
      fts_serialize (f, blob + off);
      off += fts_serialized_size (f);
    }
  return g_variant_new ("(uu@ay)", FT_PRINT_VERSION, feats->len,
                        g_variant_new_fixed_array (G_VARIANT_TYPE_BYTE, blob, total, 1));
}

static GPtrArray *
ft_print_to_feats (FpPrint *print)
{
  g_autoptr(GVariant) data = NULL;
  g_autoptr(GVariant) arr = NULL;
  GPtrArray *feats = g_ptr_array_new_with_free_func ((GDestroyNotify) fts_free);
  const guint8 *blob;
  gsize len, off = 0;
  guint32 version, n;

  g_object_get (print, "fpi-data", &data, NULL);
  if (!data || !g_variant_check_format_string (data, "(uu@ay)", FALSE))
    return feats;
  g_variant_get (data, "(uu@ay)", &version, &n, &arr);
  if (version != FT_PRINT_VERSION)
    return feats;
  blob = g_variant_get_fixed_array (arr, &len, 1);
  for (guint i = 0; i < n; i++)
    {
      size_t used = 0;
      FtsFeatures *f = fts_deserialize (blob + off, len - off, &used);
      if (!f)
        break;
      g_ptr_array_add (feats, f);
      off += used;
    }
  return feats;
}

/* Best and second best score against the templates of one print. */
static void
ft_scores (const FtsFeatures *probe, GPtrArray *templates, int *best, int *second)
{
  *best = *second = 0;
  for (guint i = 0; i < templates->len; i++)
    {
      int s = fts_match (probe, g_ptr_array_index (templates, i));
      if (s > *best)
        *second = *best, *best = s;
      else if (s > *second)
        *second = s;
    }
}

static gboolean
ft_is_match (FpiDeviceFocaltechSpi *self, int best, int second)
{
  return best >= self->threshold_solo ||
         (best >= self->threshold && second >= self->threshold2);
}

/* ------------------------------------------------------------------ actions */

static void ft_schedule_poll (FpiDeviceFocaltechSpi *self, int ms);

static void
ft_stop_poll (FpiDeviceFocaltechSpi *self)
{
  if (self->poll_source)
    {
      g_source_destroy (self->poll_source);
      self->poll_source = NULL;
    }
}

static void
ft_action_finished (FpiDeviceFocaltechSpi *self)
{
  ft_stop_poll (self);
  g_clear_pointer (&self->enroll_feats, g_ptr_array_unref);
  ft_idle (self);
}

static void
ft_fail (FpiDeviceFocaltechSpi *self, GError *error)
{
  ft_action_finished (self);
  fpi_device_action_error (FP_DEVICE (self), error);
}

static void
ft_debug_save (FpiDeviceFocaltechSpi *self, const char *tag)
{
  const char *dir = g_getenv ("FP_FOCALTECH_SPI_DEBUG_DIR");
  g_autofree char *path = NULL;

  if (!dir)
    return;
  path = g_strdup_printf ("%s/%s-%" G_GINT64_FORMAT ".png", dir, tag, g_get_real_time ());
  fts_save_debug_png (self->frame, self->base, FT_W, FT_H, path);
}

/* Ask for another touch. Enrollment continues; verify/identify end with a
 * retry error so that the caller (fprintd) asks for the finger again. */
static void
ft_retry (FpiDeviceFocaltechSpi *self, FpDeviceRetry reason)
{
  FpDevice *dev = FP_DEVICE (self);
  FpiDeviceAction action = fpi_device_get_current_action (dev);

  if (action == FPI_DEVICE_ACTION_ENROLL)
    {
      fpi_device_enroll_progress (dev, self->stage, NULL, fpi_device_retry_new (reason));
      self->wait_lift = TRUE;
      ft_schedule_poll (self, FT_POLL_MS);
    }
  else if (action == FPI_DEVICE_ACTION_VERIFY)
    {
      fpi_device_verify_report (dev, FPI_MATCH_ERROR, NULL, fpi_device_retry_new (reason));
      ft_action_finished (self);
      fpi_device_verify_complete (dev, NULL);
    }
  else
    {
      fpi_device_identify_report (dev, NULL, NULL, fpi_device_retry_new (reason));
      ft_action_finished (self);
      fpi_device_identify_complete (dev, NULL);
    }
}

/* Fraction of 8x8 blocks where the finger touches the sensor. */
static double
ft_coverage (FpiDeviceFocaltechSpi *self)
{
  int on = 0, total = 0;

  for (int by = 1; by + 8 <= FT_H - 1; by += 8)
    for (int bx = 2; bx + 8 <= FT_W - 2; bx += 8)
      {
        long sum = 0;
        for (int y = 0; y < 8; y++)
          for (int x = 0; x < 8; x++)
            {
              int i = (by + y) * FT_W + bx + x;
              sum += (long) self->base[i] - self->frame[i];
            }
        total++;
        on += (sum / 64) > FT_COVER_BLOCK_MEAN;
      }
  return (double) on / total;
}

static void
ft_handle_capture (FpiDeviceFocaltechSpi *self)
{
  FpDevice *dev = FP_DEVICE (self);
  FpiDeviceAction action = fpi_device_get_current_action (dev);
  FtsFeatures *feats = fts_extract (self->frame, self->base, FT_W, FT_H);

  ft_debug_save (self, action == FPI_DEVICE_ACTION_ENROLL ? "enroll" : "verify");

  if (!feats || feats->n < FT_MIN_KEYPOINTS)
    {
      fp_dbg ("capture rejected: %u keypoints", feats ? feats->n : 0);
      fts_free (feats);
      ft_retry (self, FP_DEVICE_RETRY_CENTER_FINGER);
      return;
    }

  if (action == FPI_DEVICE_ACTION_ENROLL)
    {
      g_ptr_array_add (self->enroll_feats, feats);
      self->stage++;
      fp_info ("enroll stage %d/%d (%u keypoints)", self->stage, FT_ENROLL_STAGES, feats->n);
      fpi_device_enroll_progress (dev, self->stage, NULL, NULL);
      if (self->stage >= FT_ENROLL_STAGES)
        {
          FpPrint *print = NULL;

          fpi_device_get_enroll_data (dev, &print);
          fpi_print_set_type (print, FPI_PRINT_RAW);
          g_object_set (print, "fpi-data", ft_feats_to_variant (self->enroll_feats), NULL);
          ft_action_finished (self);
          fpi_device_enroll_complete (dev, g_object_ref (print), NULL);
          return;
        }
      self->wait_lift = TRUE;
      ft_schedule_poll (self, FT_POLL_MS);
      return;
    }

  if (action == FPI_DEVICE_ACTION_VERIFY)
    {
      FpPrint *print = NULL;
      g_autoptr(GPtrArray) tmpl = NULL;
      int best, second;

      fpi_device_get_verify_data (dev, &print);
      tmpl = ft_print_to_feats (print);
      ft_scores (feats, tmpl, &best, &second);
      fts_free (feats);
      fp_info ("verify scores %d/%d (thresholds %d/%d or %d alone, %u templates)",
               best, second, self->threshold, self->threshold2, self->threshold_solo, tmpl->len);
      fpi_device_verify_report (dev, ft_is_match (self, best, second) ? FPI_MATCH_SUCCESS : FPI_MATCH_FAIL,
                                NULL, NULL);
      ft_action_finished (self);
      fpi_device_verify_complete (dev, NULL);
      return;
    }

  if (action == FPI_DEVICE_ACTION_IDENTIFY)
    {
      GPtrArray *prints = NULL;
      FpPrint *match = NULL;
      int best = 0;

      fpi_device_get_identify_data (dev, &prints);
      for (guint i = 0; prints && i < prints->len; i++)
        {
          FpPrint *p = g_ptr_array_index (prints, i);
          g_autoptr(GPtrArray) tmpl = ft_print_to_feats (p);
          int b, sec;

          ft_scores (feats, tmpl, &b, &sec);
          fp_dbg ("identify: print %u scores %d/%d", i, b, sec);
          if (ft_is_match (self, b, sec) && b > best)
            best = b, match = p;
        }
      fts_free (feats);
      fp_info ("identify best score %d (threshold %d)", best, self->threshold);
      fpi_device_identify_report (dev, match, NULL, NULL);
      ft_action_finished (self);
      fpi_device_identify_complete (dev, NULL);
      return;
    }

  fts_free (feats);
}

static void
ft_poll_cb (FpDevice *dev, gpointer user_data)
{
  FpiDeviceFocaltechSpi *self = FPI_DEVICE_FOCALTECH_SPI (dev);
  GError *error = NULL;
  double mean, sd;
  gboolean present;

  self->poll_source = NULL;

  if (g_cancellable_set_error_if_cancelled (fpi_device_get_cancellable (dev), &error))
    {
      ft_fail (self, error);
      return;
    }

  if (!ft_scan (self, self->img_dac, self->frame, &error))
    {
      ft_fail (self, error);
      return;
    }

  ft_finger_score (self, &mean, &sd);
  present = mean > FT_FINGER_MEAN && sd > FT_FINGER_SD;

  if (mean < FT_STALE_BASE_MEAN)
    {
      /* sensor is emptier than the reference: a finger was resting on it
       * during calibration. Take this frame as the new reference. */
      fp_dbg ("refreshing stale base (mean %.0f)", mean);
      memcpy (self->base, self->frame, sizeof (self->base));
      ft_schedule_poll (self, FT_POLL_MS);
      return;
    }

  if (!present && fabs (mean) < FT_EMPTY_MEAN)
    {
      /* slow drift compensation while the sensor is empty */
      for (int i = 0; i < FT_PIX; i++)
        self->base[i] = (self->base[i] * 7 + self->frame[i]) / 8;
    }

  if (self->wait_lift)
    {
      if (!present)
        {
          self->wait_lift = FALSE;
          fpi_device_report_finger_status_changes (dev, FP_FINGER_STATUS_NEEDED,
                                                   FP_FINGER_STATUS_PRESENT);
        }
      ft_schedule_poll (self, FT_POLL_MS);
      return;
    }

  if (!present)
    {
      self->settling = FALSE;
      ft_schedule_poll (self, FT_POLL_MS);
      return;
    }

  {
    double cov = ft_coverage (self);
    gint64 now = g_get_monotonic_time ();
    gint64 elapsed_ms;

    if (!self->settling)
      {
        /* finger just arrived: keep scanning until it covers the sensor */
        self->settling = TRUE;
        self->settle_start = now;
        self->best_cov = -1;
        fpi_device_report_finger_status_changes (dev, FP_FINGER_STATUS_PRESENT,
                                                 FP_FINGER_STATUS_NEEDED);
      }
    if (cov > self->best_cov)
      {
        self->best_cov = cov;
        memcpy (self->best, self->frame, sizeof (self->best));
      }
    elapsed_ms = (now - self->settle_start) / 1000;

    if (cov >= FT_COVER_GOOD && elapsed_ms >= FT_SETTLE_MS)
      {
        /* current frame is good */
      }
    else if (elapsed_ms < FT_SETTLE_MAX_MS)
      {
        ft_schedule_poll (self, FT_POLL_MS);
        return;
      }
    else if (self->best_cov >= FT_COVER_MIN)
      {
        memcpy (self->frame, self->best, sizeof (self->frame));
        cov = self->best_cov;
      }
    else
      {
        fp_dbg ("finger only partially on the sensor (coverage %.2f)", self->best_cov);
        self->settling = FALSE;
        ft_retry (self, FP_DEVICE_RETRY_CENTER_FINGER);
        return;
      }

    self->settling = FALSE;
    fp_dbg ("finger captured (mean %.0f, contrast %.0f, coverage %.2f, after %" G_GINT64_FORMAT " ms)",
            mean, sd, cov, elapsed_ms);
  }
  ft_handle_capture (self);
}

static void
ft_schedule_poll (FpiDeviceFocaltechSpi *self, int ms)
{
  ft_stop_poll (self);
  self->poll_source = fpi_device_add_timeout (FP_DEVICE (self), ms, ft_poll_cb, NULL, NULL);
}

static void
ft_start_action (FpDevice *dev)
{
  FpiDeviceFocaltechSpi *self = FPI_DEVICE_FOCALTECH_SPI (dev);

  /* every capture must be a deliberate new touch: wait for an empty sensor first */
  self->wait_lift = TRUE;
  self->settling = FALSE;
  self->stage = 0;
  g_clear_pointer (&self->enroll_feats, g_ptr_array_unref);
  self->enroll_feats = g_ptr_array_new_with_free_func ((GDestroyNotify) fts_free);
  fpi_device_report_finger_status (dev, FP_FINGER_STATUS_NEEDED);
  ft_schedule_poll (self, 0);
}

/* ------------------------------------------------------------------ vfuncs */

static void
ft_open (FpDevice *dev)
{
  FpiDeviceFocaltechSpi *self = FPI_DEVICE_FOCALTECH_SPI (dev);
  const char *spidev = fpi_device_get_udev_data (dev, FPI_DEVICE_UDEV_SUBTYPE_SPIDEV);
  const char *thr = g_getenv ("FP_FOCALTECH_SPI_THRESHOLD");
  const char *thr2 = g_getenv ("FP_FOCALTECH_SPI_THRESHOLD2");
  const char *thrs = g_getenv ("FP_FOCALTECH_SPI_THRESHOLD_SOLO");
  GError *error = NULL;

  self->threshold = thr ? MAX (atoi (thr), 4) : FT_DEFAULT_THRESHOLD;
  self->threshold2 = thr2 ? MAX (atoi (thr2), 3) : FT_DEFAULT_THRESHOLD2;
  self->threshold_solo = thrs ? MAX (atoi (thrs), self->threshold) : FT_DEFAULT_THRESHOLD_SOLO;
  self->spi_fd = open (spidev, O_RDWR);
  if (self->spi_fd < 0)
    {
      fpi_device_open_complete (dev, g_error_new (G_IO_ERROR, g_io_error_from_errno (errno),
                                                  "cannot open %s: %s", spidev, g_strerror (errno)));
      return;
    }
  if (!ft_spi_setup (self, &error) || !ft_chip_init (self, &error))
    {
      close (self->spi_fd);
      self->spi_fd = -1;
      fpi_device_open_complete (dev, error);
      return;
    }
  ft_idle (self);
  fpi_device_open_complete (dev, NULL);
}

static void
ft_close (FpDevice *dev)
{
  FpiDeviceFocaltechSpi *self = FPI_DEVICE_FOCALTECH_SPI (dev);

  ft_stop_poll (self);
  g_clear_pointer (&self->enroll_feats, g_ptr_array_unref);
  if (self->spi_fd >= 0)
    {
      ft_idle (self);
      close (self->spi_fd);
      self->spi_fd = -1;
    }
  fpi_device_close_complete (dev, NULL);
}

static void
fpi_device_focaltech_spi_init (FpiDeviceFocaltechSpi *self)
{
  self->spi_fd = -1;
}

static void
fpi_device_focaltech_spi_class_init (FpiDeviceFocaltechSpiClass *klass)
{
  FpDeviceClass *dev_class = FP_DEVICE_CLASS (klass);

  dev_class->id = FP_COMPONENT;
  dev_class->full_name = "FocalTech FT9362 SPI Fingerprint Sensor";
  dev_class->type = FP_DEVICE_TYPE_UDEV;
  dev_class->scan_type = FP_SCAN_TYPE_PRESS;
  dev_class->id_table = id_table;
  dev_class->nr_enroll_stages = FT_ENROLL_STAGES;
  dev_class->temp_hot_seconds = -1;

  dev_class->open = ft_open;
  dev_class->close = ft_close;
  dev_class->enroll = ft_start_action;
  dev_class->verify = ft_start_action;
  dev_class->identify = ft_start_action;

  fpi_device_class_auto_initialize_features (dev_class);
}
