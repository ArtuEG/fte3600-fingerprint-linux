/* Prueba del comparador C++ con el dataset (validacion dejando una fuera).
 *   gcc -O2 test_sift.c focaltech_spi_sift.cpp -o test_sift $(pkg-config --cflags --libs opencv4) -lstdc++ -lm
 *   ./test_sift ../dataset
 */
#include "focaltech_spi_sift.h"
#include <stdio.h>
#include <stdlib.h>

#define W 64
#define H 80

static int
load (const char *dir, const char *name, uint16_t *out)
{
  char p[512];
  unsigned char b[W * H * 2];
  FILE *f;

  snprintf (p, sizeof p, "%s/%s.raw", dir, name);
  if (!(f = fopen (p, "rb")) || fread (b, 1, sizeof b, f) != sizeof b)
    return -1;
  fclose (f);
  for (int i = 0; i < W * H; i++)
    out[i] = (b[2 * i] << 8) | b[2 * i + 1];
  return 0;
}

int
main (int argc, char **argv)
{
  const char *dir = argc > 1 ? argv[1] : "../dataset";
  static uint16_t base[W * H], img[W * H];
  FtsFeatures *A[15], *B[5];
  char name[16];

  if (load (dir, "base", base))
    return fprintf (stderr, "no se encuentra %s/base.raw\n", dir), 1;
  for (int i = 0; i < 15; i++)
    {
      snprintf (name, sizeof name, "A_%02d", i + 1);
      if (load (dir, name, img)) return 1;
      A[i] = fts_extract (img, base, W, H);
    }
  for (int i = 0; i < 5; i++)
    {
      snprintf (name, sizeof name, "B_%02d", i + 1);
      if (load (dir, name, img)) return 1;
      B[i] = fts_extract (img, base, W, H);
    }

  /* ida y vuelta por la serializacion, como hara el driver con la huella guardada */
  for (int i = 0; i < 15; i++)
    {
      size_t sz = fts_serialized_size (A[i]), used;
      uint8_t *buf = malloc (sz);
      fts_serialize (A[i], buf);
      FtsFeatures *c = fts_deserialize (buf, sz, &used);
      fts_free (A[i]);
      A[i] = c;
      free (buf);
    }

  int gmin = 1 << 30, imax = 0;
  printf ("puntos por imagen: %u\nmismo dedo:", A[0]->n);
  for (int i = 0; i < 15; i++)
    {
      int best = 0;
      for (int j = 0; j < 15; j++)
        if (j != i)
          {
            int s = fts_match (A[i], A[j]);
            best = s > best ? s : best;
          }
      printf (" %d", best);
      gmin = best < gmin ? best : gmin;
    }
  printf ("\notro dedo :");
  for (int i = 0; i < 5; i++)
    {
      int best = 0;
      for (int j = 0; j < 15; j++)
        {
          int s = fts_match (B[i], A[j]);
          best = s > best ? s : best;
        }
      printf (" %d", best);
      imax = best > imax ? best : imax;
    }
  printf ("\nminimo mismo dedo = %d, maximo otro dedo = %d -> %s\n", gmin, imax,
          gmin > imax ? "SEPARABLES" : "SE SOLAPAN");
  return 0;
}
