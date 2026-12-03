/*
 * FocalTech FT9362 (FTE3600) SPI fingerprint sensor - SIFT matcher
 *
 * Small press sensors (64x80 px) give too few minutiae for NBIS, so this
 * driver compares SIFT keypoints with a RANSAC-verified similarity transform.
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 */

#pragma once

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define FTS_DESC_LEN 128

/* Features of one capture: n keypoints, each (x, y) + 128-byte descriptor. */
typedef struct
{
  uint32_t n;
  float   *xy;      /* 2 * n floats */
  uint8_t *desc;    /* FTS_DESC_LEN * n bytes */
} FtsFeatures;

/* Extracts features from a raw frame (w*h 12-bit values) and the empty-sensor
 * base frame. Returns NULL on failure. */
FtsFeatures *fts_extract (const uint16_t *raw,
                          const uint16_t *base,
                          int             w,
                          int             h);

/* Number of geometrically consistent matches (0 = no match). */
int fts_match (const FtsFeatures *probe,
               const FtsFeatures *tmpl);

void fts_free (FtsFeatures *f);

/* Serialization: [u32 n][n * 2 * f32 xy][n * 128 desc], little endian. */
size_t       fts_serialized_size (const FtsFeatures *f);
void         fts_serialize (const FtsFeatures *f,
                            uint8_t           *out);
FtsFeatures *fts_deserialize (const uint8_t *in,
                              size_t         len,
                              size_t        *consumed);

/* Optional: write the enhanced 8-bit image used for matching (debugging). */
int fts_save_debug_png (const uint16_t *raw,
                        const uint16_t *base,
                        int             w,
                        int             h,
                        const char     *path);

#ifdef __cplusplus
}
#endif
