/*
 * FocalTech FT9362 (FTE3600) SPI fingerprint sensor - SIFT matcher
 *
 * Pipeline (validated offline in eval/eval_sift.py, 15/15 genuine, 0/5 impostor):
 *   diff = base - raw  ->  crop shield (1 row top/bottom, 2 cols left/right)
 *   -> 1..99 percentile normalization to 8 bit, inverted (ridges dark)
 *   -> 2x bicubic upscale -> CLAHE(2.0, 4x4) -> SIFT(contrast 0.01, edge 20)
 *   match: kNN ratio 0.75 -> RANSAC partial affine (4 px), scale in [0.8, 1.25]
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2.1 of the License, or (at your option) any later version.
 */

#include "focaltech_spi_sift.h"

#include <cmath>
#include <cstring>
#include <vector>
#include <algorithm>

#include <opencv2/core.hpp>
#include <opencv2/imgproc.hpp>
#include <opencv2/features2d.hpp>
#include <opencv2/calib3d.hpp>
#include <opencv2/imgcodecs.hpp>

static double
percentile (std::vector<float> v, double p)
{
  /* Same as numpy.percentile (linear interpolation). */
  std::sort (v.begin (), v.end ());
  double pos = p / 100.0 * (v.size () - 1);
  size_t lo = (size_t) std::floor (pos);
  size_t hi = std::min (lo + 1, v.size () - 1);
  double t = pos - lo;
  return v[lo] * (1 - t) + v[hi] * t;
}

static cv::Mat
enhance (const uint16_t *raw, const uint16_t *base, int w, int h)
{
  const int y0 = 1, y1 = h - 1, x0 = 2, x1 = w - 2;
  cv::Mat d (y1 - y0, x1 - x0, CV_32F);
  std::vector<float> vals;

  vals.reserve (d.total ());
  for (int y = y0; y < y1; y++)
    for (int x = x0; x < x1; x++)
      {
        float v = (float) base[y * w + x] - (float) raw[y * w + x];
        d.at<float> (y - y0, x - x0) = v;
        vals.push_back (v);
      }

  double lo = percentile (vals, 1), hi = percentile (vals, 99);
  double rng = std::max (hi - lo, 1.0);
  cv::Mat g (d.size (), CV_8U);
  for (int y = 0; y < d.rows; y++)
    for (int x = 0; x < d.cols; x++)
      {
        double v = (d.at<float> (y, x) - lo) / rng * 255.0;
        v = std::min (255.0, std::max (0.0, v));
        g.at<uint8_t> (y, x) = (uint8_t) (255 - (int) v);
      }

  cv::Mat up;
  cv::resize (g, up, cv::Size (), 2.0, 2.0, cv::INTER_CUBIC);
  cv::Ptr<cv::CLAHE> clahe = cv::createCLAHE (2.0, cv::Size (4, 4));
  cv::Mat out;
  clahe->apply (up, out);
  return out;
}

extern "C" FtsFeatures *
fts_extract (const uint16_t *raw, const uint16_t *base, int w, int h)
{
  try
    {
      cv::Mat img = enhance (raw, base, w, h);
      cv::Ptr<cv::SIFT> sift = cv::SIFT::create (0, 3, 0.01, 20, 1.6, CV_8U);
      std::vector<cv::KeyPoint> kps;
      cv::Mat desc;
      sift->detectAndCompute (img, cv::noArray (), kps, desc);

      FtsFeatures *f = (FtsFeatures *) calloc (1, sizeof (FtsFeatures));
      f->n = (uint32_t) kps.size ();
      f->xy = (float *) malloc (sizeof (float) * 2 * std::max<size_t> (f->n, 1));
      f->desc = (uint8_t *) malloc (FTS_DESC_LEN * std::max<size_t> (f->n, 1));
      for (uint32_t i = 0; i < f->n; i++)
        {
          f->xy[2 * i] = kps[i].pt.x;
          f->xy[2 * i + 1] = kps[i].pt.y;
          memcpy (f->desc + FTS_DESC_LEN * i, desc.ptr<uint8_t> (i), FTS_DESC_LEN);
        }
      return f;
    }
  catch (...)
    {
      return NULL;
    }
}

extern "C" int
fts_match (const FtsFeatures *a, const FtsFeatures *b)
{
  if (!a || !b || a->n < 3 || b->n < 3)
    return 0;
  try
    {
      cv::Mat da, db;
      cv::Mat (a->n, FTS_DESC_LEN, CV_8U, (void *) a->desc).convertTo (da, CV_32F);
      cv::Mat (b->n, FTS_DESC_LEN, CV_8U, (void *) b->desc).convertTo (db, CV_32F);

      cv::BFMatcher bf (cv::NORM_L2);
      std::vector<std::vector<cv::DMatch>> knn;
      bf.knnMatch (da, db, knn, 2);

      std::vector<cv::Point2f> src, dst;
      for (auto &m : knn)
        if (m.size () == 2 && m[0].distance < 0.75f * m[1].distance)
          {
            src.emplace_back (a->xy[2 * m[0].queryIdx], a->xy[2 * m[0].queryIdx + 1]);
            dst.emplace_back (b->xy[2 * m[0].trainIdx], b->xy[2 * m[0].trainIdx + 1]);
          }
      if (src.size () < 3)
        return 0;

      cv::Mat inl;
      cv::Mat M = cv::estimateAffinePartial2D (src, dst, inl, cv::RANSAC, 4.0);
      if (M.empty ())
        return 0;
      double s = std::hypot (M.at<double> (0, 0), M.at<double> (1, 0));
      if (s <= 0.8 || s >= 1.25)
        return 0;
      return cv::countNonZero (inl);
    }
  catch (...)
    {
      return 0;
    }
}

extern "C" void
fts_free (FtsFeatures *f)
{
  if (!f)
    return;
  free (f->xy);
  free (f->desc);
  free (f);
}

extern "C" size_t
fts_serialized_size (const FtsFeatures *f)
{
  return 4 + (size_t) f->n * (8 + FTS_DESC_LEN);
}

extern "C" void
fts_serialize (const FtsFeatures *f, uint8_t *out)
{
  uint32_t n = f->n;
  memcpy (out, &n, 4);   /* x86 / little endian only (driver is x86 only) */
  memcpy (out + 4, f->xy, (size_t) n * 8);
  memcpy (out + 4 + (size_t) n * 8, f->desc, (size_t) n * FTS_DESC_LEN);
}

extern "C" FtsFeatures *
fts_deserialize (const uint8_t *in, size_t len, size_t *consumed)
{
  uint32_t n;
  if (len < 4)
    return NULL;
  memcpy (&n, in, 4);
  size_t need = 4 + (size_t) n * (8 + FTS_DESC_LEN);
  if (n > 100000 || len < need)
    return NULL;
  FtsFeatures *f = (FtsFeatures *) calloc (1, sizeof (FtsFeatures));
  f->n = n;
  f->xy = (float *) malloc (std::max<size_t> ((size_t) n * 8, 8));
  f->desc = (uint8_t *) malloc (std::max<size_t> ((size_t) n * FTS_DESC_LEN, 1));
  memcpy (f->xy, in + 4, (size_t) n * 8);
  memcpy (f->desc, in + 4 + (size_t) n * 8, (size_t) n * FTS_DESC_LEN);
  if (consumed)
    *consumed = need;
  return f;
}

extern "C" int
fts_save_debug_png (const uint16_t *raw, const uint16_t *base, int w, int h, const char *path)
{
  try
    {
      return cv::imwrite (path, enhance (raw, base, w, h)) ? 0 : -1;
    }
  catch (...)
    {
      return -1;
    }
}
