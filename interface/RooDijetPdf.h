//---------------------------------------------------------------------------
#ifndef HiggsAnalysis_CombinedLimit_RooDijetPdf_h
#define HiggsAnalysis_CombinedLimit_RooDijetPdf_h
//---------------------------------------------------------------------------
#include "RooAbsPdf.h"
#include "RooRealProxy.h"
//---------------------------------------------------------------------------
class RooAbsReal;

#include <TH1.h>

//---------------------------------------------------------------------------
class RooDijetAbsPdf : public RooAbsPdf
{
public:
   RooDijetAbsPdf() {}

  RooDijetAbsPdf(const char *name, const char *title,
	       RooAbsReal& x, RooAbsReal& p1, RooAbsReal& p2, RooAbsReal& sqrts) :
     RooAbsPdf(name, title), _x("x", "Dependent variable", this, x),
       _p1("p1", "p1", this, p1), _p2("p2", "p2", this, p2), _sqrts("sqrts","sqrts",this,sqrts) {}

  RooDijetAbsPdf(const RooDijetAbsPdf& other, const char* name=0) :
     RooAbsPdf(other, name), _x("x", this, other._x), _p1("p1", this, other._p1), _p2("p2", this, other._p2), _sqrts("sqrts", this, other._sqrts) {}

   inline virtual ~RooDijetAbsPdf() { }

  // all integrals need to be calculated numerically
  Int_t getAnalyticalIntegral(RooArgSet& allVars, RooArgSet& analVars, const char* rangeName=0) const override { return 0; }
  //   Double_t analyticalIntegral(Int_t code, const char* rangeName=0) const;

protected:   
  
  RooRealProxy _x;        // dependent variable
  RooRealProxy _p1;       // p1
  RooRealProxy _p2;       // p2
  RooRealProxy _sqrts;    // sqrts
  
  virtual Double_t evaluate() const override=0;
  ClassDefOverride(RooDijetAbsPdf,1) // Declare this for CINT
};

class RooDijet1Pdf : public RooDijetAbsPdf
{
 public:
  using RooDijetAbsPdf::RooDijetAbsPdf;

   virtual TObject* clone(const char* newname) const override { return new RooDijet1Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(RooDijet1Pdf,1) // Declare this for CINT
};

class RooDijet2Pdf : public RooDijetAbsPdf
{
 public:
  using RooDijetAbsPdf::RooDijetAbsPdf;

   virtual TObject* clone(const char* newname) const override { return new RooDijet2Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(RooDijet2Pdf,1) // Declare this for CINT
};

class RooDijet3Pdf : public RooDijetAbsPdf
{
 public:
  using RooDijetAbsPdf::RooDijetAbsPdf;

   virtual TObject* clone(const char* newname) const override { return new RooDijet3Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(RooDijet3Pdf,1) // Declare this for CINT
};


// Three-shape-parameter versions; p1=a, p2=b, p3=c and z=x/sqrts.
// Parameter ranges and monotonicity constraints are configured by the fit.
class Roo3DijetAbsPdf : public RooDijetAbsPdf
{
 public:
  Roo3DijetAbsPdf() {}

  Roo3DijetAbsPdf(const char *name, const char *title,
                 RooAbsReal& x, RooAbsReal& p1, RooAbsReal& p2,
                 RooAbsReal& p3, RooAbsReal& sqrts) :
    RooDijetAbsPdf(name, title, x, p1, p2, sqrts),
    _p3("p3", "p3", this, p3) {}

  Roo3DijetAbsPdf(const Roo3DijetAbsPdf& other, const char* name=0) :
    RooDijetAbsPdf(other, name), _p3("p3", this, other._p3) {}

  virtual ~Roo3DijetAbsPdf() {}

 protected:
  RooRealProxy _p3;
  Double_t evaluate() const override=0;
  ClassDefOverride(Roo3DijetAbsPdf,1)
};

// Plus-dijet: (1+z)^p1 * z^(p2+p3*log(z)).
class Roo3Dijet1Pdf : public Roo3DijetAbsPdf
{
 public:
  using Roo3DijetAbsPdf::Roo3DijetAbsPdf;
  TObject* clone(const char* newname) const override { return new Roo3Dijet1Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(Roo3Dijet1Pdf,1)
};

// Square-root power-exponential: z^p1 * exp(p2*sqrt(z)+p3*z).
class Roo3Dijet2Pdf : public Roo3DijetAbsPdf
{
 public:
  using Roo3DijetAbsPdf::Roo3DijetAbsPdf;
  TObject* clone(const char* newname) const override { return new Roo3Dijet2Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(Roo3Dijet2Pdf,1)
};

// Square-root dijet: (1-sqrt(z))^p1 * z^(p2+p3*log(z)).
class Roo3Dijet3Pdf : public Roo3DijetAbsPdf
{
 public:
  using Roo3DijetAbsPdf::Roo3DijetAbsPdf;
  TObject* clone(const char* newname) const override { return new Roo3Dijet3Pdf(*this,newname); }
 protected:
  Double_t evaluate() const override;
  ClassDefOverride(Roo3Dijet3Pdf,1)
};

//---------------------------------------------------------------------------
#endif
